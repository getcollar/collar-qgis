"""Optional XYZ basemaps. Esri tiles go through Collar; the Location Platform key never ships here."""

from collections import OrderedDict
from urllib.parse import quote, unquote

from qgis.core import (
    Qgis,
    QgsBilinearRasterResampler,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsMessageLog,
    QgsNetworkAccessManager,
    QgsProject,
    QgsRasterLayer,
    QgsRectangle,
)
from qgis.PyQt.QtCore import QTimer

from .esri_coverage import (
    DEFAULT_ZMAX,
    MAX_ZOOM,
    TILES,
    VIEW_PROBE_MIN_ZOOM,
    clamp_zmax,
    tile_for,
    view_zoom,
)
from .geo_scope import (
    DEFAULT_BUFFER_KM,
    DEFAULT_PROVIDER,
    DEFAULT_SCOPE,
    buffer_bounds,
    clamp_buffer_km,
    esri_tile_query,
    extents_intersect,
    is_legacy_wide_scope,
    resolve_provider_id,
    resolve_scope_id,
    zmin_for_span_degrees,
)
from .imagery import ZoomProbe, probe_zoom
from .network import ORIGIN

# Plain Esri imagery URL, as users add it by hand; used to recognise unmanaged layers.
ESRI_TILES = 'https://services.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}'
_basemap_ticket = None
_basemap_session = False
_esri_available = True
_ticket_preprocessor = None


def set_basemap_ticket(ticket):
    global _basemap_ticket
    _basemap_ticket = ticket.strip() if isinstance(ticket, str) and ticket.strip() else None
    install_ticket_preprocessor()


def current_basemap_ticket():
    return _basemap_ticket


def set_esri_available(enabled):
    global _esri_available
    _esri_available = bool(enabled)


def esri_available():
    return _esri_available


def set_basemap_session(active):
    """Collar basemaps load only while a signed-in session is active."""
    global _basemap_session
    _basemap_session = bool(active)
    if not _basemap_session:
        set_esri_available(True)
        set_basemap_ticket(None)
        pause_managed_basemaps()
    else:
        restore_managed_basemaps()


def basemap_session_active():
    return _basemap_session


def _attach_ticket(request):
    url = request.url().toString()
    if _basemap_ticket and ORIGIN in url and '/api/maps/tiles/esri/' in url:
        request.setRawHeader(b'X-Collar-Tile-Ticket', _basemap_ticket.encode('ascii'))


def install_ticket_preprocessor():
    global _ticket_preprocessor
    if _ticket_preprocessor is None:
        _ticket_preprocessor = QgsNetworkAccessManager.setRequestPreprocessor(_attach_ticket)
    return _ticket_preprocessor


def remove_ticket_preprocessor():
    global _ticket_preprocessor
    if _ticket_preprocessor is not None:
        QgsNetworkAccessManager.removeRequestPreprocessor(_ticket_preprocessor)
        _ticket_preprocessor = None


def current_basemap_extent():
    for layer in managed_basemap_layers():
        extent = _parse_extent_property(layer.customProperty('collar/basemap_extent'))
        if extent is not None:
            return extent
    return None


def esri_proxy_url(style, extent=None):
    url = ORIGIN + '/api/maps/tiles/esri/' + style + '/{z}/{x}/{y}'
    extent = extent if extent is not None else current_basemap_extent()
    if extent is not None and not extent.isEmpty():
        url += '?' + esri_tile_query(
            extent.xMinimum(),
            extent.yMinimum(),
            extent.xMaximum(),
            extent.yMaximum(),
        )
    return url


PROVIDERS = {
    'esri_imagery': {
        'id': 'esri_imagery',
        'name': 'Esri World Imagery',
        'kind': 'esri_imagery',
        'url': TILES,
        'attribution': (
            'Powered by Esri — Source: Esri, Vantor, GeoEye, Earthstar Geographics, '
            'CNES/Airbus DS, USDA, USGS, AeroGRID, IGN, and the GIS User Community'
        ),
        'attribution_url': 'https://www.esri.com',
        'credit_html': (
            '<a href="https://www.esri.com">Powered by Esri</a> — '
            'Source: Esri, Vantor, GeoEye, Earthstar Geographics, CNES/Airbus DS, USDA, USGS, '
            'AeroGRID, IGN, and the GIS User Community'
        ),
    },
    'esri_topo': {
        'id': 'esri_topo',
        'name': 'Esri World Topographic',
        'kind': 'xyz',
        'url': ORIGIN + '/api/maps/tiles/esri/topo/{z}/{x}/{y}',
        'attribution': (
            'Powered by Esri — Sources: Esri, TomTom, Garmin, FAO, NOAA, USGS, '
            '© OpenStreetMap contributors, and the GIS User Community'
        ),
        'attribution_url': 'https://www.esri.com',
        'credit_html': (
            '<a href="https://www.esri.com">Powered by Esri</a> — '
            'Sources: Esri, TomTom, Garmin, FAO, NOAA, USGS, © OpenStreetMap contributors, '
            'and the GIS User Community'
        ),
    },
    'osm': {
        'id': 'osm',
        'name': 'OpenStreetMap',
        'kind': 'xyz',
        'url': 'https://tile.openstreetmap.org/{z}/{x}/{y}.png',
        'attribution': '© OpenStreetMap contributors',
        'attribution_url': 'https://www.openstreetmap.org/copyright',
        'credit_html': (
            '<a href="https://www.openstreetmap.org/copyright">© OpenStreetMap contributors</a>'
        ),
    },
}

_watcher = None


def provider_meta(provider_id):
    return PROVIDERS.get(provider_id) or PROVIDERS[DEFAULT_PROVIDER]


def _wgs84_rectangle(west, south, east, north):
    return QgsRectangle(west, south, east, north)


def buffer_wgs84_extent(extent, buffer_km):
    """Expand a WGS84 extent by roughly buffer_km in each direction."""
    if extent is None or extent.isEmpty():
        return None
    return _wgs84_rectangle(
        *buffer_bounds(
            extent.xMinimum(),
            extent.yMinimum(),
            extent.xMaximum(),
            extent.yMaximum(),
            buffer_km,
        )
    )


def zmin_for_extent(extent):
    """Pick a conservative XYZ zmin so world tiles are not requested for small scopes."""
    if extent is None or extent.isEmpty():
        return 0
    return zmin_for_span_degrees(extent.width())


def extent_from_bounds(bounds):
    """Build a WGS84 rectangle from Collar API bounds {minLng,minLat,maxLng,maxLat}."""
    if not isinstance(bounds, dict):
        return None
    try:
        west = float(bounds['minLng'])
        south = float(bounds['minLat'])
        east = float(bounds['maxLng'])
        north = float(bounds['maxLat'])
    except (KeyError, TypeError, ValueError):
        return None
    if not all(map(lambda value: value == value, (west, south, east, north))):
        return None
    if east < west or north < south:
        return None
    rectangle = _wgs84_rectangle(west, south, east, north)
    return None if rectangle.isEmpty() else rectangle


def scope_extent(scope_id, project_extent=None, buffer_km=DEFAULT_BUFFER_KM):
    resolve_scope_id(scope_id)
    if project_extent is None or project_extent.isEmpty():
        raise ValueError('No Collar project extent is available yet. Load project layers first.')
    buffered = buffer_wgs84_extent(project_extent, clamp_buffer_km(buffer_km))
    return buffered, zmin_for_extent(buffered)


def _layer_wgs84_extent(layer, project, wgs84):
    """A connected vector layer's extent in WGS84, or None when it should not count."""
    try:
        if layer.type() != Qgis.LayerType.Vector:
            return None
        # Global reference layers must not inflate a project-area basemap, even when
        # they were loaded for this project.
        if project is not None and layer.customProperty('collar/scope') == 'organisation':
            return None
        extent = layer.extent()
        if extent is None or extent.isEmpty():
            return None
        source_crs = layer.crs() if layer.crs().isValid() else wgs84
        if source_crs != wgs84:
            transform = QgsCoordinateTransform(source_crs, wgs84, QgsProject.instance())
            extent = transform.transformBoundingBox(extent)
    except Exception:
        # A layer removed mid-scan or an extent that cannot be transformed is left out;
        # the other layers still define the area. No layer details are logged.
        QgsMessageLog.logMessage(
            'A layer extent could not be read and was left out of the basemap area.',
            'Collar',
            Qgis.MessageLevel.Info,
        )
        return None
    return extent


def project_vector_extent(organisation=None, project=None):
    """Union of connected Collar vector layers in WGS84, optionally scoped to org/project."""
    from .layers import connected_layers

    combined = QgsRectangle()
    combined.setNull()
    wgs84 = QgsCoordinateReferenceSystem('EPSG:4326')
    for layer in connected_layers(organisation, project):
        extent = _layer_wgs84_extent(layer, project, wgs84)
        if extent is None:
            continue
        if combined.isNull():
            combined = QgsRectangle(extent)
        else:
            combined.combineExtentWith(extent)
    return None if combined.isNull() else combined


def resolve_project_extent(organisation=None, project=None, api_bounds=None):
    """Prefer Collar API project bounds, then local project vectors."""
    api_extent = extent_from_bounds(api_bounds)
    if api_extent is not None:
        return api_extent
    return project_vector_extent(organisation, project)


def managed_basemap_layers():
    return [
        layer
        for layer in QgsProject.instance().mapLayers().values()
        if isinstance(layer, QgsRasterLayer) and layer.customProperty('collar/basemap')
    ]


def remove_managed_basemaps():
    project = QgsProject.instance()
    for layer in managed_basemap_layers():
        project.removeMapLayer(layer.id())


def xyz_uri(tile_url, zmin=0, zmax=MAX_ZOOM):
    return (
        'type=xyz&url='
        + quote(tile_url, safe='')
        + '&zmin='
        + str(int(zmin))
        + '&zmax='
        + str(int(zmax))
        + '&crs=EPSG:3857'
    )


def ensure_attribution(layer, meta):
    metadata = layer.metadata()
    if not metadata.title():
        metadata.setTitle(meta['name'])
    if meta['attribution'] not in metadata.rights():
        metadata.setRights(metadata.rights() + [meta['attribution']])
    if not metadata.abstract():
        metadata.setAbstract(
            'Online basemap. ' + meta['attribution'] + '. Provider terms and attribution apply.'
        )
    layer.setMetadata(metadata)
    layer.serverProperties().setAttribution(meta['attribution'])
    layer.serverProperties().setAttributionUrl(meta['attribution_url'])


def _to_layer_crs(extent_wgs84, layer):
    if extent_wgs84 is None or extent_wgs84.isEmpty():
        return None
    wgs84 = QgsCoordinateReferenceSystem('EPSG:4326')
    target = layer.crs() if layer.crs().isValid() else QgsCoordinateReferenceSystem('EPSG:3857')
    if target == wgs84:
        return QgsRectangle(extent_wgs84)
    transform = QgsCoordinateTransform(wgs84, target, QgsProject.instance())
    return transform.transformBoundingBox(extent_wgs84)


def apply_layer_extent(layer, extent_wgs84):
    converted = _to_layer_crs(extent_wgs84, layer)
    if converted is None:
        return
    layer.setExtent(converted)


def zoom_canvas_to_extent(canvas, extent_wgs84):
    if canvas is None or extent_wgs84 is None or extent_wgs84.isEmpty():
        return
    wgs84 = QgsCoordinateReferenceSystem('EPSG:4326')
    destination = canvas.mapSettings().destinationCrs()
    if destination.isValid() and destination != wgs84:
        transform = QgsCoordinateTransform(wgs84, destination, QgsProject.instance())
        extent = transform.transformBoundingBox(extent_wgs84)
    else:
        extent = QgsRectangle(extent_wgs84)
    canvas.setExtent(extent)
    canvas.refresh()


def is_esri_imagery(provider_id):
    return provider_meta(provider_id)['kind'] == 'esri_imagery'


def basemap_uri(provider_id, zmin=0, zmax=None, extent=None):
    meta = provider_meta(provider_id)
    if meta['kind'] == 'esri_imagery':
        # Stop at Esri's deepest real level; QGIS enlarges it when zoomed in further.
        return xyz_uri(esri_proxy_url('satellite', extent), zmin=zmin, zmax=clamp_zmax(zmax))
    if provider_id == 'esri_topo':
        return xyz_uri(esri_proxy_url('topo', extent), zmin=zmin, zmax=22)
    return xyz_uri(meta['url'], zmin=zmin)


def _layer_tree_node(layer):
    return QgsProject.instance().layerTreeRoot().findLayer(layer.id())


def pause_managed_basemap(layer):
    node = _layer_tree_node(layer)
    if node is None:
        return
    if node.itemVisibilityChecked():
        layer.setCustomProperty('collar/basemap_paused', True)
        node.setItemVisibilityChecked(False)


def resume_managed_basemap(layer):
    if not layer.customProperty('collar/basemap_paused'):
        return
    node = _layer_tree_node(layer)
    layer.removeCustomProperty('collar/basemap_paused')
    if node is not None:
        node.setItemVisibilityChecked(True)


def pause_managed_basemaps():
    for layer in managed_basemap_layers():
        pause_managed_basemap(layer)


def canvas_wgs84_extent(canvas):
    if canvas is None:
        return None
    extent = canvas.extent()
    if extent is None or extent.isEmpty():
        return None
    source = canvas.mapSettings().destinationCrs()
    wgs84 = QgsCoordinateReferenceSystem('EPSG:4326')
    if source.isValid() and source != wgs84:
        extent = QgsCoordinateTransform(source, wgs84, QgsProject.instance()).transformBoundingBox(
            extent
        )
    return extent


def clip_managed_basemaps(canvas):
    """Hide Collar basemaps when the canvas is outside the project area, so QGIS stops requesting tiles."""
    view = canvas_wgs84_extent(canvas)
    view_box = (
        None
        if view is None
        else (view.xMinimum(), view.yMinimum(), view.xMaximum(), view.yMaximum())
    )
    for layer in managed_basemap_layers():
        allowed = _parse_extent_property(layer.customProperty('collar/basemap_extent'))
        allowed_box = (
            None
            if allowed is None
            else (
                allowed.xMinimum(),
                allowed.yMinimum(),
                allowed.xMaximum(),
                allowed.yMaximum(),
            )
        )
        if not basemap_session_active() or is_legacy_wide_scope(
            layer.customProperty('collar/basemap_scope')
        ):
            pause_managed_basemap(layer)
        elif view_box is None or allowed_box is None or extents_intersect(view_box, allowed_box):
            resume_managed_basemap(layer)
        else:
            pause_managed_basemap(layer)


def update_managed_basemap(layer, provider_id=None, zmin=None, extent_wgs84=None, zmax=None):
    provider_id = resolve_provider_id(
        provider_id or layer.customProperty('collar/basemap') or DEFAULT_PROVIDER
    )
    if zmin is None:
        try:
            zmin = int(layer.customProperty('collar/basemap_zmin', 0))
        except (TypeError, ValueError):
            zmin = 0
    if zmax is None:
        zmax = layer.customProperty('collar/basemap_zmax')
    if extent_wgs84 is not None:
        apply_layer_extent(layer, extent_wgs84)
        layer.setCustomProperty(
            'collar/basemap_extent',
            ','.join(
                str(value)
                for value in (
                    extent_wgs84.xMinimum(),
                    extent_wgs84.yMinimum(),
                    extent_wgs84.xMaximum(),
                    extent_wgs84.yMaximum(),
                )
            ),
        )
    uri = basemap_uri(
        provider_id,
        zmin=zmin,
        zmax=zmax,
        extent=extent_wgs84
        if extent_wgs84 is not None
        else _parse_extent_property(layer.customProperty('collar/basemap_extent')),
    )
    meta = provider_meta(provider_id)
    if layer.source() != uri:
        renderer = layer.renderer().clone() if layer.renderer() else None
        metadata = layer.metadata()
        layer.setDataSource(uri, layer.name(), 'wms')
        if renderer:
            layer.setRenderer(renderer)
        layer.setMetadata(metadata)
    layer.setCustomProperty('collar/basemap', provider_id)
    layer.setCustomProperty('collar/basemap_zmin', int(zmin))
    if is_esri_imagery(provider_id):
        layer.setCustomProperty('collar/basemap_zmax', clamp_zmax(zmax))
    else:
        layer.removeCustomProperty('collar/basemap_zmax')
    layer.resampleFilter().setZoomedInResampler(QgsBilinearRasterResampler())
    ensure_attribution(layer, meta)
    layer.triggerRepaint()


def _parse_extent_property(value):
    if not value:
        return None
    try:
        parts = [float(part) for part in str(value).split(',')]
    except (TypeError, ValueError):
        return None
    if len(parts) != 4:
        return None
    return QgsRectangle(*parts)


def restore_managed_basemaps(*_):
    install_ticket_preprocessor()
    for layer in QgsProject.instance().mapLayers().values():
        raw = layer.customProperty('collar/basemap')
        if not raw or not isinstance(layer, QgsRasterLayer):
            continue
        provider_id = resolve_provider_id(raw)
        needs_ticket = provider_id in ('esri_imagery', 'esri_topo')
        if (
            not basemap_session_active()
            or (needs_ticket and (not _basemap_ticket or not _esri_available))
            or is_legacy_wide_scope(layer.customProperty('collar/basemap_scope'))
        ):
            pause_managed_basemap(layer)
            continue
        resume_managed_basemap(layer)
        extent = _parse_extent_property(layer.customProperty('collar/basemap_extent'))
        try:
            zmin = int(layer.customProperty('collar/basemap_zmin', 0))
        except (TypeError, ValueError):
            zmin = 0
        try:
            update_managed_basemap(layer, provider_id=provider_id, zmin=zmin, extent_wgs84=extent)
        except ValueError as error:
            QgsMessageLog.logMessage(str(error), 'Collar', Qgis.MessageLevel.Warning)


restore_esri_basemaps = restore_managed_basemaps


class ImageryZoomWatcher:
    """Re-check Esri coverage for the area in view and move the imagery layer's zmax to it.

    Only runs when the canvas is zoomed in close enough for zmax to matter. Answers are
    remembered per ~1 km cell, so panning around one site does not repeat requests.
    """

    DEBOUNCE_MS = 700
    MAX_REMEMBERED = 512

    def __init__(self, canvas):
        self.canvas = canvas
        self.probe = None
        self.known = OrderedDict()
        self.timer = QTimer()
        self.timer.setSingleShot(True)
        self.timer.setInterval(self.DEBOUNCE_MS)
        self.timer.timeout.connect(self.check)
        canvas.extentsChanged.connect(self.timer.start)

    def esri_layers(self):
        return [
            layer
            for layer in managed_basemap_layers()
            if is_esri_imagery(resolve_provider_id(layer.customProperty('collar/basemap')))
            and not layer.customProperty('collar/basemap_paused')
        ]

    def view(self):
        settings = self.canvas.mapSettings()
        extent = self.canvas.extent()
        width = settings.outputSize().width()
        if extent.isEmpty() or width <= 0:
            return None
        source = settings.destinationCrs()
        project = QgsProject.instance()
        mercator_crs = QgsCoordinateReferenceSystem('EPSG:3857')
        wgs84 = QgsCoordinateReferenceSystem('EPSG:4326')
        mercator = (
            extent
            if source == mercator_crs
            else QgsCoordinateTransform(source, mercator_crs, project).transformBoundingBox(extent)
        )
        lonlat = (
            extent
            if source == wgs84
            else QgsCoordinateTransform(source, wgs84, project).transformBoundingBox(extent)
        )
        return view_zoom(mercator.width() / width), lonlat

    def check(self):
        clip_managed_basemaps(self.canvas)
        if not self.esri_layers():
            return
        try:
            view = self.view()
        except Exception:
            return
        if view is None or view[0] < VIEW_PROBE_MIN_ZOOM:
            return
        rect = view[1]
        bounds = (rect.xMinimum(), rect.yMinimum(), rect.xMaximum(), rect.yMaximum())
        cell = (15,) + tile_for(rect.center().x(), rect.center().y(), 15)
        if cell in self.known:
            self.known.move_to_end(cell)
            self.apply(self.known[cell])
            return
        if self.probe is not None:
            self.probe.cancel()
        self.probe = ZoomProbe(bounds, lambda zoom: self.probed(cell, zoom))
        self.probe.start()

    def probed(self, cell, zoom):
        self.probe = None
        if zoom is None:
            return
        self.known[cell] = zoom
        while len(self.known) > self.MAX_REMEMBERED:
            self.known.popitem(last=False)
        self.apply(zoom)

    def apply(self, zoom):
        for layer in self.esri_layers():
            if clamp_zmax(layer.customProperty('collar/basemap_zmax')) != zoom:
                update_managed_basemap(layer, zmax=zoom)

    def stop(self):
        self.timer.stop()
        try:
            self.canvas.extentsChanged.disconnect(self.timer.start)
        except (RuntimeError, TypeError):
            pass
        if self.probe is not None:
            self.probe.cancel()
            self.probe = None


def start_imagery(canvas):
    """Follow the canvas so Esri imagery zooms as deep as Esri has imagery."""
    global _watcher
    stop_imagery()
    install_ticket_preprocessor()
    if canvas is not None:
        _watcher = ImageryZoomWatcher(canvas)
        clip_managed_basemaps(canvas)
    return _watcher


def stop_imagery():
    global _watcher
    if _watcher is not None:
        _watcher.stop()
        _watcher = None
    remove_ticket_preprocessor()


def esri_zmax_for(extent_wgs84):
    """Deepest Esri level with imagery across a small area, or the default if unknown."""
    if extent_wgs84 is None or extent_wgs84.isEmpty():
        return DEFAULT_ZMAX
    zoom = probe_zoom(
        (
            extent_wgs84.xMinimum(),
            extent_wgs84.yMinimum(),
            extent_wgs84.xMaximum(),
            extent_wgs84.yMaximum(),
        )
    )
    return DEFAULT_ZMAX if zoom is None else zoom


def has_raster_basemap():
    return any(
        layer.type() == Qgis.LayerType.Raster
        for layer in QgsProject.instance().mapLayers().values()
    )


def has_managed_basemap(provider_id=None):
    for layer in QgsProject.instance().mapLayers().values():
        raw = layer.customProperty('collar/basemap')
        if not raw:
            source = unquote(layer.source()) if isinstance(layer, QgsRasterLayer) else ''
            if (
                'World_Imagery/MapServer/tile' in source
                or '/api/maps/tiles/esri/satellite/' in source
            ):
                return provider_id in (None, 'esri_imagery')
            continue
        resolved = resolve_provider_id(raw)
        if provider_id is None or resolved == provider_id:
            return True
    return False


def has_esri_basemap():
    return has_managed_basemap('esri_imagery')


def credit_html(provider_id=None):
    if provider_id:
        return provider_meta(provider_id)['credit_html']
    for layer in QgsProject.instance().mapLayers().values():
        raw = layer.customProperty('collar/basemap')
        if raw:
            return provider_meta(resolve_provider_id(raw))['credit_html']
    return PROVIDERS[DEFAULT_PROVIDER]['credit_html']


def place_basemap_layer(layer):
    project = QgsProject.instance()
    project.addMapLayer(layer, False)
    project.layerTreeRoot().addLayer(layer)
    root = project.layerTreeRoot()
    if root.hasCustomLayerOrder():
        order = [item for item in root.customLayerOrder() if item.id() != layer.id()]
        root.setCustomLayerOrder(order + [layer])


def add_basemap(
    provider_id=DEFAULT_PROVIDER,
    scope_id=DEFAULT_SCOPE,
    buffer_km=DEFAULT_BUFFER_KM,
    organisation=None,
    project=None,
    canvas=None,
    api_bounds=None,
    replace_existing=True,
):
    provider_id = resolve_provider_id(provider_id)
    scope_id = resolve_scope_id(scope_id)
    buffer_km = clamp_buffer_km(buffer_km)
    project_extent = resolve_project_extent(organisation, project, api_bounds=api_bounds)
    extent, zmin = scope_extent(scope_id, project_extent, buffer_km)
    meta = provider_meta(provider_id)
    zmax = esri_zmax_for(project_extent) if is_esri_imagery(provider_id) else DEFAULT_ZMAX

    existing = managed_basemap_layers()
    if replace_existing and existing:
        # Keep a single Collar-managed basemap; retarget it when the project/options change.
        primary = existing[0]
        for layer in existing[1:]:
            QgsProject.instance().removeMapLayer(layer.id())
        update_managed_basemap(
            primary, provider_id=provider_id, zmin=zmin, extent_wgs84=extent, zmax=zmax
        )
        if primary.name() != meta['name']:
            primary.setName(meta['name'])
        primary.setCustomProperty('collar/basemap_scope', scope_id)
        primary.setCustomProperty('collar/basemap_buffer_km', buffer_km)
        if organisation:
            primary.setCustomProperty('collar/basemap_organisation', organisation)
        if project:
            primary.setCustomProperty('collar/basemap_project', project)
        zoom_canvas_to_extent(canvas, extent)
        return primary

    for layer in QgsProject.instance().mapLayers().values():
        raw = layer.customProperty('collar/basemap')
        legacy_esri = isinstance(layer, QgsRasterLayer) and (
            'World_Imagery/MapServer/tile' in unquote(layer.source())
            or '/api/maps/tiles/esri/satellite/' in unquote(layer.source())
        )
        if resolve_provider_id(raw) == provider_id or (
            provider_id == 'esri_imagery' and legacy_esri and not raw
        ):
            if raw or legacy_esri:
                update_managed_basemap(
                    layer, provider_id=provider_id, zmin=zmin, extent_wgs84=extent, zmax=zmax
                )
                layer.setCustomProperty('collar/basemap_scope', scope_id)
                layer.setCustomProperty('collar/basemap_buffer_km', buffer_km)
                if organisation:
                    layer.setCustomProperty('collar/basemap_organisation', organisation)
                if project:
                    layer.setCustomProperty('collar/basemap_project', project)
                zoom_canvas_to_extent(canvas, extent)
                return layer

    uri = basemap_uri(provider_id, zmin=zmin, zmax=zmax, extent=extent)
    layer = QgsRasterLayer(uri, meta['name'], 'wms')
    if not layer.isValid():
        raise ValueError(
            'Could not add the selected basemap. Check the QGIS WMS/XYZ provider, or add your own basemap in QGIS.'
        )
    layer.setCustomProperty('collar/basemap', provider_id)
    layer.setCustomProperty('collar/basemap_zmin', int(zmin))
    if is_esri_imagery(provider_id):
        layer.setCustomProperty('collar/basemap_zmax', clamp_zmax(zmax))
    layer.setCustomProperty('collar/basemap_scope', scope_id)
    layer.setCustomProperty('collar/basemap_buffer_km', buffer_km)
    if organisation:
        layer.setCustomProperty('collar/basemap_organisation', organisation)
    if project:
        layer.setCustomProperty('collar/basemap_project', project)
    layer.resampleFilter().setZoomedInResampler(QgsBilinearRasterResampler())
    ensure_attribution(layer, meta)
    apply_layer_extent(layer, extent)
    layer.setCustomProperty(
        'collar/basemap_extent',
        ','.join(
            str(value)
            for value in (
                extent.xMinimum(),
                extent.yMinimum(),
                extent.xMaximum(),
                extent.yMaximum(),
            )
        ),
    )
    place_basemap_layer(layer)
    zoom_canvas_to_extent(canvas, extent)
    return layer


def add_esri_basemap(
    canvas=None, organisation=None, project=None, buffer_km=DEFAULT_BUFFER_KM, api_bounds=None
):
    """Compatibility wrapper used by older call sites."""
    return add_basemap(
        provider_id='esri_imagery',
        scope_id='project',
        buffer_km=buffer_km,
        organisation=organisation,
        project=project,
        canvas=canvas,
        api_bounds=api_bounds,
    )
