"""Optional public XYZ basemaps. Collar credentials are never attached to tile requests."""

from urllib.parse import quote, unquote

from qgis.core import (
    Qgis,
    QgsBilinearRasterResampler,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsMessageLog,
    QgsProject,
    QgsRasterLayer,
    QgsRectangle,
)

from .geo_scope import (
    DEFAULT_BUFFER_KM,
    DEFAULT_PROVIDER,
    DEFAULT_SCOPE,
    MAX_BUFFER_KM,
    MIN_BUFFER_KM,
    PROVIDER_LABELS,
    SCOPE_BOUNDS,
    SCOPE_LABELS,
    buffer_bounds,
    clamp_buffer_km,
    resolve_provider_id,
    resolve_scope_id,
    zmin_for_span_degrees,
)
from .imagery import MAX_ZOOM, ImageryService, set_min_zoom

# Retained for smoke tests and older project URIs that pointed at Esri directly.
ESRI_TILES = 'https://services.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}'

PROVIDERS = {
    'esri_imagery': {
        'id': 'esri_imagery',
        'name': 'Esri World Imagery',
        'kind': 'esri_proxy',
        'attribution': (
            'Tiles © Esri — Source: Esri, Maxar, Earthstar Geographics, and the GIS User Community'
        ),
        'attribution_url': (
            'https://www.arcgis.com/home/item.html?id=10df2279f9684e4a9f6a7f08febac2a9'
        ),
        'credit_html': (
            '<a href="https://www.arcgis.com/home/item.html?id=10df2279f9684e4a9f6a7f08febac2a9">'
            'Imagery © Esri, Maxar, Earthstar Geographics and the GIS User Community</a>'
        ),
    },
    'esri_topo': {
        'id': 'esri_topo',
        'name': 'Esri World Topographic',
        'kind': 'xyz',
        'url': (
            'https://services.arcgisonline.com/ArcGIS/rest/services/'
            'World_Topo_Map/MapServer/tile/{z}/{y}/{x}'
        ),
        'attribution': 'Tiles © Esri — Esri, HERE, Garmin, FAO, NOAA, USGS, © OpenStreetMap contributors',
        'attribution_url': (
            'https://www.arcgis.com/home/item.html?id=30e5fe3149c34df1ba922e6f5bbf808f'
        ),
        'credit_html': (
            '<a href="https://www.arcgis.com/home/item.html?id=30e5fe3149c34df1ba922e6f5bbf808f">'
            'Map © Esri, HERE, Garmin, FAO, NOAA, USGS, OpenStreetMap contributors</a>'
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

_service = None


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
    scope_id = resolve_scope_id(scope_id)
    if scope_id == 'project':
        if project_extent is None or project_extent.isEmpty():
            raise ValueError(
                'No Collar project extent is available yet. Load project layers first, '
                'or choose Australia / a state scope in the basemap options.'
            )
        buffered = buffer_wgs84_extent(project_extent, buffer_km)
        return buffered, zmin_for_extent(buffered)
    bounds = SCOPE_BOUNDS[scope_id]
    rectangle = _wgs84_rectangle(*bounds)
    return rectangle, zmin_for_extent(rectangle)


def project_vector_extent(organisation=None, project=None):
    """Union of connected Collar vector layers in WGS84, optionally scoped to org/project."""
    from .layers import connected_layers

    layers = connected_layers(organisation, project)
    combined = QgsRectangle()
    combined.setNull()
    wgs84 = QgsCoordinateReferenceSystem('EPSG:4326')
    for layer in layers:
        try:
            if layer.type() != Qgis.LayerType.Vector:
                continue
            # Global reference layers must not inflate a project-area basemap.
            if (
                project is not None
                and layer.customProperty('collar/scope') == 'organisation'
                and layer.customProperty('collar/project') != project
            ):
                continue
            if project is not None and layer.customProperty('collar/scope') == 'organisation':
                # Still skip globals even when they were loaded for this project.
                continue
            extent = layer.extent()
        except Exception:
            continue
        if extent is None or extent.isEmpty():
            continue
        source_crs = layer.crs() if layer.crs().isValid() else wgs84
        try:
            if source_crs != wgs84:
                transform = QgsCoordinateTransform(source_crs, wgs84, QgsProject.instance())
                extent = transform.transformBoundingBox(extent)
        except Exception:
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


def imagery_uri(zmin=0):
    global _service
    if _service is None:
        try:
            _service = ImageryService()
        except OSError as error:
            raise ValueError(
                'Could not enable Collar imagery. Allow QGIS to use local connections, or add your own basemap.'
            ) from error
    set_min_zoom(zmin)
    return (
        'type=xyz&url='
        + quote(_service.url, safe='')
        + '&zmin='
        + str(int(zmin))
        + '&zmax='
        + str(MAX_ZOOM)
        + '&crs=EPSG:3857'
    )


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


def basemap_uri(provider_id, zmin=0):
    meta = provider_meta(provider_id)
    if meta['kind'] == 'esri_proxy':
        return imagery_uri(zmin=zmin)
    return xyz_uri(meta['url'], zmin=zmin)


def update_managed_basemap(layer, provider_id=None, zmin=None, extent_wgs84=None):
    provider_id = resolve_provider_id(
        provider_id or layer.customProperty('collar/basemap') or DEFAULT_PROVIDER
    )
    if zmin is None:
        try:
            zmin = int(layer.customProperty('collar/basemap_zmin', 0))
        except (TypeError, ValueError):
            zmin = 0
    uri = basemap_uri(provider_id, zmin=zmin)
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
    layer.resampleFilter().setZoomedInResampler(QgsBilinearRasterResampler())
    ensure_attribution(layer, meta)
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
    for layer in QgsProject.instance().mapLayers().values():
        raw = layer.customProperty('collar/basemap')
        if not raw or not isinstance(layer, QgsRasterLayer):
            continue
        provider_id = resolve_provider_id(raw)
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


def stop_imagery():
    global _service
    set_min_zoom(0)
    if _service is not None:
        _service.close()
        _service = None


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
            if 'World_Imagery/MapServer/tile' in source:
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
    project_extent = (
        resolve_project_extent(organisation, project, api_bounds=api_bounds)
        if scope_id == 'project'
        else None
    )
    extent, zmin = scope_extent(scope_id, project_extent, buffer_km)
    meta = provider_meta(provider_id)

    existing = managed_basemap_layers()
    if replace_existing and existing:
        # Keep a single Collar-managed basemap; retarget it when the project/options change.
        primary = existing[0]
        for layer in existing[1:]:
            QgsProject.instance().removeMapLayer(layer.id())
        update_managed_basemap(primary, provider_id=provider_id, zmin=zmin, extent_wgs84=extent)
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
        legacy_esri = (
            isinstance(layer, QgsRasterLayer)
            and 'World_Imagery/MapServer/tile' in unquote(layer.source())
        )
        if resolve_provider_id(raw) == provider_id or (
            provider_id == 'esri_imagery' and legacy_esri and not raw
        ):
            if raw or legacy_esri:
                update_managed_basemap(
                    layer, provider_id=provider_id, zmin=zmin, extent_wgs84=extent
                )
                layer.setCustomProperty('collar/basemap_scope', scope_id)
                layer.setCustomProperty('collar/basemap_buffer_km', buffer_km)
                if organisation:
                    layer.setCustomProperty('collar/basemap_organisation', organisation)
                if project:
                    layer.setCustomProperty('collar/basemap_project', project)
                zoom_canvas_to_extent(canvas, extent)
                return layer

    uri = basemap_uri(provider_id, zmin=zmin)
    layer = QgsRasterLayer(uri, meta['name'], 'wms')
    if not layer.isValid():
        raise ValueError(
            'Could not add the selected basemap. Check the QGIS WMS/XYZ provider, or add your own basemap in QGIS.'
        )
    layer.setCustomProperty('collar/basemap', provider_id)
    layer.setCustomProperty('collar/basemap_zmin', int(zmin))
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


def add_esri_basemap(canvas=None, organisation=None, project=None, buffer_km=DEFAULT_BUFFER_KM, api_bounds=None):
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
