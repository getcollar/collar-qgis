import os
import sys
import tempfile
from pathlib import Path

from qgis.core import QgsApplication, QgsProject, QgsRasterLayer, QgsVectorLayerUtils

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from qgis.PyQt.QtWidgets import QMainWindow

app = QgsApplication([], False, tempfile.mkdtemp(prefix='collar-qgis-profile-'))
if os.environ.get('QGIS_PLUGINPATH'):
    QgsApplication.setPluginPath(os.environ['QGIS_PLUGINPATH'])
app.initQgis()
if os.environ.get('QGIS_PLUGINPATH'):
    from qgis.core import QgsProviderRegistry
    from qgis.PyQt.QtCore import QDir

    QgsProviderRegistry.instance().setLibraryDirectory(QDir(os.environ['QGIS_PLUGINPATH']))
profile = tempfile.mkdtemp(prefix='collar-qgis-smoke-')
QgsApplication.qgisSettingsDirPath = staticmethod(lambda: profile)
from collar_qgis.layers import apply_results, create_layer, pending, replace
from collar_qgis.plugin import CollarPlugin

f = {
    'type': 'Feature',
    'id': 'f',
    'geometry': {'type': 'Point', 'coordinates': [121, -30]},
    'properties': {
        'id': 'f',
        'revision': 1,
        'kind': 'marker',
        'name': 'Marker',
        'notes': None,
        'editable': True,
    },
}
layer = create_layer('Test', 'Point', [f], 'test-org', 'test-project', 'marker', True)
assert pending(layer) == [], pending(layer)
layer.startEditing()
feature = next(layer.getFeatures())
layer.changeAttributeValue(feature.id(), layer.fields().indexFromName('name'), 'Changed')
assert layer.commitChanges()
changes = pending(layer)
assert changes[0][1]['attributes']['name'] == 'Changed', changes
apply_results(
    layer,
    changes,
    [{'changeId': changes[0][1]['changeId'], 'status': 'applied', 'id': 'f', 'revision': 2}],
)
assert pending(layer) == [], pending(layer)
f['properties']['revision'] = 2
replace(layer, [f])
assert pending(layer) == [], pending(layer)
# Project persistence must restore the working copy and connection without a credential.
project_path = tempfile.mktemp(suffix='.qgz')
QgsProject.instance().setFileName(project_path)
assert QgsProject.instance().write()
QgsProject.instance().clear()
assert QgsProject.instance().read(project_path)
loaded = next(iter(QgsProject.instance().mapLayers().values()))
assert loaded.isValid()
assert pending(loaded) == [], pending(loaded)
print('Persistent layers, edits, acknowledgement, refresh and project reopening passed')


class FakeIface:
    canvas = None

    def __init__(self):
        self.window = QMainWindow()

    def mainWindow(self):
        return self.window

    def messageBar(self):
        return self

    def pushSuccess(self, *a):
        pass

    def pushWarning(self, *a):
        pass

    def setActiveLayer(self, layer):
        self.active = layer

    def activeLayer(self):
        return getattr(self, 'active', None)

    def mapCanvas(self):
        return self.canvas

    def addPluginToMenu(self, *a):
        pass

    def addPluginToVectorMenu(self, *a):
        pass

    def addToolBarIcon(self, *a):
        pass

    def addCustomActionForLayerType(self, *a):
        pass

    def addDockWidget(self, area, dock):
        self.window.addDockWidget(area, dock)

    def removeDockWidget(self, dock):
        self.window.removeDockWidget(dock)

    def removePluginMenu(self, *a):
        pass

    def removePluginVectorMenu(self, *a):
        pass

    def removeToolBarIcon(self, *a):
        pass

    def removeCustomActionForLayerType(self, *a):
        pass


iface = FakeIface()
plugin = CollarPlugin(iface)


class MemorySettings:
    def __init__(self):
        self.data = {}

    def value(self, key, default=None):
        return self.data.get(key, default)

    def setValue(self, key, value):
        self.data[key] = value


class MemoryToken:
    auth_id = ''

    def read(self):
        return 'test-token' if self.auth_id else None

    def clear(self):
        self.auth_id = ''


plugin.preferences_store = MemorySettings()
plugin.store = MemoryToken()
plugin.initGui()
assert plugin.dock
# Signed-in identity comes from /me; no identity or credential is saved as a UI preference.
from qgis.PyQt.QtCore import Qt

from collar_qgis.ui import preferences

assert not plugin.connect_button.isHidden() and plugin.signout_button.isHidden()
assert not plugin.timer.isActive()
original_call = plugin.call
original_orgs = plugin.fetch_organisations
seen = []
plugin.store.auth_id = 'test-auth'
plugin.call = lambda method, path, body, done, **kwargs: (
    seen.append(path),
    done({'user': {'name': '<b>Demo planner</b>', 'email': 'kai@collar.local'}}),
)
plugin.fetch_organisations = lambda: None
plugin.fetch_identity()
assert seen == ['/api/v1/me', '/api/v1/maps/basemap']
assert plugin.connection_state == 'connected' and plugin.timer.isActive()
assert plugin.connect_button.isHidden() and not plugin.signout_button.isHidden()
assert plugin.account_name.text() == '<b>Demo planner</b>'
assert plugin.account_name.textFormat() == Qt.TextFormat.PlainText
plugin.set_busy(True)
assert plugin.connect_button.isHidden()
plugin.set_busy(False)
# Save/Cancel and a single separate settings window, with a bounded timer interval.
plugin.show_settings()
settings = plugin.settings_dialog
settings.interval.setCurrentIndex(settings.interval.findData(300))
settings.reject()
assert plugin.preferences['seconds'] == 120 and plugin.preferences_store.data == {}
plugin.show_settings()
assert plugin.settings_dialog is settings and settings.interval.currentData() == 120
settings.interval.setCurrentIndex(settings.interval.findData(300))
settings.basemap.setChecked(False)
settings.accept()
assert plugin.timer.interval() == 300000
prefs = preferences(plugin.preferences_store)
assert prefs['enabled'] is True and prefs['seconds'] == 300 and prefs['basemap'] is False
assert prefs['basemapProvider'] == 'esri_imagery'
assert prefs['basemapScope'] == 'project'
assert prefs['basemapBufferKm'] == 25
assert {
    'collar/autoRefreshEnabled',
    'collar/refreshSeconds',
    'collar/includeBasemap',
    'collar/basemapProvider',
    'collar/basemapScope',
    'collar/basemapBufferKm',
}.issubset(set(plugin.preferences_store.data))
plugin.show_settings()
settings.enabled.setChecked(False)
settings.accept()
assert not plugin.timer.isActive()
plugin.preferences_store.data['collar/refreshSeconds'] = -1
assert preferences(plugin.preferences_store)['seconds'] == 120
plugin.preferences_store.data['collar/refreshSeconds'] = 'invalid'
assert preferences(plugin.preferences_store)['seconds'] == 120
# An expired session signs out locally and offers Connect immediately.
plugin.update_connection('expired')
assert not plugin.timer.isActive()
assert not plugin.connect_button.isHidden() and plugin.signout_button.isHidden()
assert plugin.identity is None and plugin.store.auth_id == ''
plugin.call = original_call
plugin.fetch_organisations = original_orgs
import collar_qgis.plugin as plugin_module

original_request = plugin_module.request


class DeferredTask:
    http_status = None
    connection_error = False


callbacks = []
tasks = []


def deferred_request(method, path, token, organisation, body, callback):
    task = DeferredTask()
    callbacks.append(callback)
    tasks.append(task)
    return task


plugin_module.request = deferred_request
plugin.store.auth_id = 'test-auth'
plugin.identity = {'name': 'Demo planner', 'email': 'kai@collar.local'}
plugin.update_connection('connected')
plugin.call('GET', '/api/v1/me', None, lambda result: None)
tasks[-1].connection_error = True
callbacks[-1](None, 'Could not reach Collar.')
assert plugin.connection_state == 'issue' and plugin.connect_button.isHidden()
assert plugin.refresh_paused and not plugin.timer.isActive()
plugin.call('GET', '/api/v1/me', None, lambda result: None)
callbacks[-1]({}, None)
assert plugin.connection_state == 'connected'
assert plugin.refresh_paused and not plugin.timer.isActive()
plugin.call('GET', '/api/v1/me', None, lambda result: None)
tasks[-1].http_status = 401
callbacks[-1](None, 'Session expired. Connect to Collar again.')
assert plugin.connection_state == 'expired' and not plugin.timer.isActive()
assert not plugin.connect_button.isHidden() and plugin.signout_button.isHidden()
assert plugin.identity is None and plugin.store.auth_id == ''
plugin.refresh_paused = False
plugin.preferences['enabled'] = True
plugin.configure_refresh()
assert not plugin.timer.isActive()
plugin_module.request = lambda method, path, token, organisation, body, callback: callback({}, None)
plugin.signout()
plugin_module.request = original_request
assert plugin.identity is None and plugin.account_email.text() == ''
assert not plugin.connect_button.isHidden() and plugin.signout_button.isHidden()
assert not plugin.timer.isActive()
# Render fictional demo content for native layout review.
plugin.store.auth_id = 'test-auth'
plugin.identity = {'name': 'Demo planner', 'email': 'kai@collar.local'}
plugin.update_connection('connected')
plugin.status.setText('Choose a project to load your layers.')
iface.window.resize(440, 1050)
iface.window.show()
app.processEvents()
plugin.dock.grab().save('/tmp/collar-qgis-panel.png')
plugin.show_settings()
app.processEvents()
settings.grab().save('/tmp/collar-qgis-settings.png')
settings.reject()
print(
    'Identity, safe account rendering, connection controls, settings persistence and refresh timers passed'
)
from qgis.PyQt.QtCore import QTimer
from qgis.PyQt.QtWidgets import QDialog

# Exercise Qt 5/6-scoped dialog enums and read-only conflict comparison panels.
QTimer.singleShot(
    0, lambda: [widget.reject() for widget in app.topLevelWidgets() if isinstance(widget, QDialog)]
)
change = {
    'changeId': 'test',
    'action': 'update',
    'kind': 'marker',
    'attributes': {'name': 'Local'},
    'geometry': f['geometry'],
}
plugin.review_conflicts(
    [((loaded, 'f', change), {'status': 'conflict', 'current': {'name': 'Remote', 'revision': 2}})],
    ['Changed in Collar'],
)
assert iface.active is loaded
# Native feature-form defaults generate a stable client key without exposing reserved fields.
new = QgsVectorLayerUtils.createFeature(loaded)
assert new['client_key'] and str(new['client_key']) != 'NULL'
assert loaded.editFormConfig().readOnly(loaded.fields().indexFromName('revision'))
# Reopening and refreshing an older combined project separates footprints by purpose.
from qgis.core import Qgis
from qgis.PyQt.QtGui import QColor

from collar_qgis.basemaps import (
    add_basemap,
    has_raster_basemap,
    set_basemap_session,
    set_basemap_ticket,
)
from collar_qgis.layers import archive_combined_layer, connected_layers

loaded.setCustomProperty('collar/managed', False)
plugin.organisations.blockSignals(True)
plugin.organisations.addItem('Outback Minerals', 'test-org')
plugin.projects.blockSignals(True)
plugin.projects.addItem('Ironbark', 'test-project')
plugin.style_config = {
    'mapStyle': {
        'holeColors': {'ready': '#123456'},
        'layers': {'proposedPad': '#123abc'},
        'fillOpacity': {'proposedPad': 0.3},
    },
    'featureStyles': {},
}
polygon = {
    'type': 'Polygon',
    'coordinates': [[[121, -30], [121.001, -30], [121.001, -30.001], [121, -30]]],
}
operational = [
    {
        'type': 'Feature',
        'id': 'hole:h',
        'geometry': {'type': 'Point', 'coordinates': [121, -30]},
        'properties': {
            'id': 'h',
            'entity_type': 'hole',
            'holeId': 'IBRC26042',
            'operationalState': 'ready',
            'qgisRevision': 'a' * 64,
        },
    },
    {
        'type': 'Feature',
        'id': 'pad:h',
        'geometry': polygon,
        'properties': {'id': 'pad:h', 'entity_type': 'proposed_pad', 'holeCode': 'IBRC26042'},
    },
    {
        'type': 'Feature',
        'id': 'sump:h:s',
        'geometry': polygon,
        'properties': {'id': 'sump:h:s', 'entity_type': 'proposed_sump', 'holeCode': 'IBRC26042'},
    },
    {
        'type': 'Feature',
        'id': 'disturbance:h',
        'geometry': polygon,
        'properties': {
            'id': 'disturbance:h',
            'entity_type': 'disturbance',
            'holeCode': 'IBRC26042',
        },
    },
]
legacy = create_layer(
    'Old combined polygons',
    'Polygon',
    operational[1:],
    'test-org',
    'test-project',
    'operational',
    False,
)
legacy.setCustomProperty('collar/source', '/api/v1/qgis/projects/test-project/operational')
plugin.call = lambda method, path, body, callback, **kwargs: callback(
    {'type': 'FeatureCollection', 'features': operational}
)
plugin.notify = lambda text: None
plugin.refresh()
by_category = {
    layer.customProperty('collar/category'): layer
    for layer in connected_layers('test-org', 'test-project')
}
assert set(by_category) == {'holes', 'proposed_pad', 'proposed_sump', 'disturbance'}, by_category
assert all(layer.featureCount() == 1 for layer in by_category.values())
assert legacy.customProperty('collar/legacy_archived')
assert legacy.featureCount() == 3
assert not QgsProject.instance().layerTreeRoot().findLayer(legacy.id()).isVisible()
assert by_category['proposed_pad'].name() == 'Proposed pads'
assert by_category['proposed_pad'].renderer().symbol().color().name() == '#123abc'
assert abs(by_category['proposed_pad'].renderer().symbol().color().alphaF() - 0.3) < 0.01
ready_category = next(
    item for item in by_category['holes'].renderer().categories() if item.value() == 'ready'
)
assert ready_category.symbol().color().name() == '#123456', ready_category.symbol().color().name()
by_category['proposed_pad'].renderer().symbol().setColor(QColor('#ff00ff'))
style_before = by_category['proposed_pad'].renderer().dump()
plugin.refresh()
assert by_category['proposed_pad'].renderer().dump() == style_before
assert all(layer.featureCount() == 1 for layer in by_category.values())
assert len(connected_layers('test-org', 'test-project')) == 4
# Hole labels follow the same halo width rule as the web, including custom label settings.
from qgis.core import QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsPointXY, QgsRectangle
from qgis.gui import QgsMapCanvas, QgsMapToolPan

from collar_qgis.layers import default_style

hole_layer = by_category['holes']
custom_style = {'mapStyle': {'holeLabel': {'size': 20, 'color': '#123456', 'haloColor': '#fedcba'}}}
default_style(hole_layer, custom_style)
label = hole_layer.labeling().settings().format()
assert label.size() == 20 and label.color().name() == '#123456'
assert abs(label.buffer().size() - 6.8) < 0.001
assert label.buffer().color().name() == '#fedcba' and label.buffer().opacity() == 1
assert label.buffer().fillBufferInterior()
# Exercise the actual nonmodal review and canvas overlays with a projected map.
iface.canvas = QgsMapCanvas()
iface.canvas.resize(720, 480)
iface.canvas.setDestinationCrs(QgsCoordinateReferenceSystem('EPSG:3857'))
iface.canvas.setLayers([hole_layer])
projected = QgsCoordinateTransform(
    hole_layer.crs(), iface.canvas.mapSettings().destinationCrs(), QgsProject.instance()
)
origin = projected.transform(QgsPointXY(121, -30))
iface.canvas.setExtent(
    QgsRectangle(origin.x() - 250, origin.y() - 170, origin.x() + 250, origin.y() + 170)
)
previous_tool = QgsMapToolPan(iface.canvas)
iface.canvas.setMapTool(previous_tool)
iface.setActiveLayer(hole_layer)
feature = next(hole_layer.getFeatures())
hole_layer.selectByIds([feature.id()])
geometry_before = feature.geometry().asWkt()
requests = []
plugin.call = lambda method, path, body, callback, **kwargs: requests.append(
    (method, path, body, callback)
)
plugin.propose_move()
review = plugin.move_review
assert review is not None and review.isVisible()
assert not plugin.organisations.isEnabled() and not plugin.projects.isEnabled()
assert requests == [] and not review.submit_button.isEnabled()
assert iface.canvas.mapTool() is review.tool and hole_layer.readOnly()
proposed = projected.transform(QgsPointXY(121.001, -30.001))
review.pick(proposed, Qt.MouseButton.RightButton)
assert review.target is None
review.pick(proposed, Qt.MouseButton.LeftButton)
assert abs(review.target.x() - 121.001) < 0.000001
assert abs(review.target.y() + 30.001) < 0.000001
assert review.proposed_marker.isVisible() and review.line.isVisible()
assert len(review.line.asGeometry().asPolyline()) == 2
assert 'Distance:' in review.coordinates.text() and requests == []
review.reason.setPlainText('x' * 2001)
assert not review.submit_button.isEnabled()
review.reason.setPlainText('Avoid the mapped drainage line.')
assert review.submit_button.isEnabled()
iface.canvas.show()
iface.canvas.refresh()
# Render a real label against a contrasting background to review the custom halo.
from qgis.core import QgsMapRendererParallelJob

hole_layer.removeSelection()
render_settings = iface.canvas.mapSettings()
render_settings.setBackgroundColor(QColor('#53624f'))
render_job = QgsMapRendererParallelJob(render_settings)
render_job.start()
render_job.waitForFinished()
assert not render_job.renderedImage().isNull()
render_job.renderedImage().save('/tmp/collar-qgis-hole-label.png')
hole_layer.selectByIds([feature.id()])
app.processEvents()
review.grab().save('/tmp/collar-qgis-move-review.png')
iface.canvas.grab().save('/tmp/collar-qgis-move-preview.png')
review.submit_button.click()
assert len(requests) == 1 and review.busy and not review.cancel_button.isEnabled()
method, path, payload, complete = requests[-1]
assert method == 'POST' and path.endswith('/holes/h/move')
assert abs(payload['lng'] - 121.001) < 0.000001 and payload['revision'] == 'a' * 64
assert payload['comment'] == 'Avoid the mapped drainage line.'
review.submit_button.click()
assert len(requests) == 1
# Failed requests retain the review; retry keeps its idempotency key.
plugin.error('Synthetic request failure')
assert (
    plugin.move_review is review and review.target is not None and review.submit_button.isEnabled()
)
review.submit_button.click()
assert len(requests) == 2 and requests[-1][2]['clientId'] == payload['clientId']
requests[-1][3]({'status': 'pending'})
assert plugin.move_review is None and review.cleaned
assert iface.canvas.mapTool() is previous_tool
assert (
    next(hole_layer.getFeatures()).geometry().asWkt() == geometry_before and hole_layer.readOnly()
)
# Cancel creates no request and removes both markers and the line.
plugin.propose_move()
review = plugin.move_review
review.pick(proposed, Qt.MouseButton.LeftButton)
review.reason.setPlainText('Cancelled proposal')
count = len(requests)
review.cancel_button.click()
assert plugin.move_review is None and review.cleaned and len(requests) == count
assert iface.canvas.mapTool() is previous_tool and plugin.organisations.isEnabled()
# Removing the source layer invalidates the review rather than submitting stale context.
plugin.propose_move()
review = plugin.move_review
review.layers_removed([hole_layer.id()])
assert plugin.move_review is None and review.cleaned
print(
    'Projected move preview, marker/line, review-before-submit, retry, cancel and source cleanup passed'
)
operational_without_sumps = [
    row for row in operational if row['properties']['entity_type'] != 'proposed_sump'
]
plugin.call = lambda method, path, body, callback, **kwargs: callback(
    {'type': 'FeatureCollection', 'features': operational_without_sumps}
)
plugin.refresh()
assert by_category['proposed_sump'].featureCount() == 0
plugin.refresh()
assert by_category['proposed_sump'].featureCount() == 0
protected_local = create_layer(
    'Local legacy draft',
    'Polygon',
    operational[1:],
    'test-org',
    'test-project',
    'operational',
    True,
)
assert not archive_combined_layer(protected_local)
assert not protected_local.customProperty('collar/legacy_archived', False)
# XYZ provider setup is validated without rendering or requesting customer map tiles.
root = QgsProject.instance().layerTreeRoot()
root.setHasCustomLayerOrder(True)
root.setCustomLayerOrder(list(QgsProject.instance().mapLayers().values()))
from qgis.core import QgsProviderRegistry

assert 'wms' in QgsProviderRegistry.instance().providerList(), (
    'Load the QGIS provider plugins for the XYZ basemap test'
)
set_basemap_session(True)
set_basemap_ticket('smoke-ticket')
basemap = add_basemap(
    provider_id='esri_imagery',
    api_bounds={'minLng': 121.0, 'minLat': -30.1, 'maxLng': 121.2, 'maxLat': -29.9},
)
assert basemap.isValid() and has_raster_basemap()
assert basemap.providerType() == 'wms'
assert 'authcfg' not in basemap.source() and 'token=' not in basemap.source()
assert 'arcgisonline.com' not in basemap.source()
assert 'Esri' in basemap.metadata().rights()[0]
assert 'Esri' in basemap.serverProperties().attribution()
assert root.children()[-1].layerId() == basemap.id()
assert root.customLayerOrder()[-1].id() == basemap.id()
assert (
    add_basemap(
        provider_id='esri_imagery',
        api_bounds={'minLng': 121.0, 'minLat': -30.1, 'maxLng': 121.2, 'maxLat': -29.9},
    ).id()
    == basemap.id()
)
assert (
    len(
        [
            layer
            for layer in QgsProject.instance().mapLayers().values()
            if layer.type() == Qgis.LayerType.Raster
        ]
    )
    == 1
)
# Esri imagery loads through Collar's tile proxy via the QGIS XYZ provider, capped at
# Esri's deepest real level for the area so QGIS enlarges it instead of asking for
# tiles Esri does not have. No local tile server is involved.
from urllib.parse import quote, unquote

from collar_qgis import basemaps, imagery
from collar_qgis.esri_coverage import DEFAULT_ZMAX, TILES, sample_points, tile_for

source = unquote(basemap.source())
assert TILES in source and '127.0.0.1' not in source, source
assert 'arcgisonline.com' not in source, source
assert 'smoke-ticket' not in source, source
assert 't=' not in source, source
assert 'bbox=' in source, source
assert 'zmax=' + str(DEFAULT_ZMAX) in source
assert basemap.customProperty('collar/basemap_zmax') == DEFAULT_ZMAX


def fake_head(deepest, unknown=False):
    def head(key, answer):
        answer(key, None if unknown else key[0] <= deepest)

    return head


kalgoorlie = (121.46, -30.76, 121.48, -30.74)
assert imagery.probe_zoom(kalgoorlie, fake_head(17)) == 17
assert imagery.probe_zoom(kalgoorlie, fake_head(19)) == 19
assert imagery.probe_zoom(kalgoorlie, fake_head(15)) == 16
assert imagery.probe_zoom(kalgoorlie, fake_head(19, unknown=True)) is None
# One sample without z18+ keeps the whole layer at z17, so no part of the view has gaps.
patch = sample_points(*kalgoorlie)[1]


def patchy_head(key, answer):
    answer(key, key[0] <= 17 or key[1:] != tile_for(patch[0], patch[1], key[0]))


assert imagery.probe_zoom(kalgoorlie, patchy_head) == 17
# Upgrade layers from the old loopback imagery server in place, keeping their settings.
old_id = basemap.id()
old_opacity = 0.65
basemap.renderer().setOpacity(old_opacity)
basemap.setDataSource(
    'type=xyz&url='
    + quote('http://127.0.0.1:50123/esri/{z}/{x}/{y}.png', safe='')
    + '&zmin=0&zmax=19&crs=EPSG:3857',
    basemap.name(),
    'wms',
)
basemap.renderer().setOpacity(old_opacity)
basemap.removeCustomProperty('collar/basemap_zmax')
basemaps.restore_esri_basemaps()
source = unquote(basemap.source())
assert basemap.id() == old_id and basemap.isValid()
assert TILES in source and '127.0.0.1' not in source and 'zmax=17' in source, source
assert abs(basemap.renderer().opacity() - old_opacity) < 0.001
assert (
    'Esri' in basemap.metadata().rights()[0] and 'Esri' in basemap.serverProperties().attribution()
)
assert basemap.resampleFilter().zoomedInResampler().type() == 'bilinear'
assert 'authcfg' not in basemap.source() and 'token=' not in basemap.source()
assert 'arcgisonline.com' not in basemap.source()
basemap.setCustomProperty('collar/basemap_zmax', 18)
basemaps.restore_esri_basemaps()
assert 'zmax=18' in unquote(basemap.source())
# The canvas watcher re-checks coverage only when zoomed in, and remembers each area.
from qgis.gui import QgsMapCanvas

probes = []


class FakeProbe:
    def __init__(self, bounds, done, head=None):
        probes.append(bounds)
        self.done = done

    def start(self):
        self.done(19)
        return self

    def cancel(self):
        pass


watch_canvas = QgsMapCanvas()
watch_canvas.resize(512, 512)
watch_canvas.setDestinationCrs(QgsCoordinateReferenceSystem('EPSG:3857'))
watch_canvas.show()
real_probe = basemaps.ZoomProbe
basemaps.ZoomProbe = FakeProbe
watcher = basemaps.ImageryZoomWatcher(watch_canvas)
try:
    to_mercator = QgsCoordinateTransform(
        QgsCoordinateReferenceSystem('EPSG:4326'),
        QgsCoordinateReferenceSystem('EPSG:3857'),
        QgsProject.instance(),
    )
    watch_canvas.setExtent(to_mercator.transformBoundingBox(QgsRectangle(112.5, -44, 154, -9.5)))
    watcher.check()
    assert probes == [] and 'zmax=18' in unquote(basemap.source())
    site = to_mercator.transform(QgsPointXY(121.1, -30.0))
    watch_canvas.setExtent(
        QgsRectangle(site.x() - 600, site.y() - 600, site.x() + 600, site.y() + 600)
    )
    watcher.check()
    assert len(probes) == 1, probes
    assert 'zmax=19' in unquote(basemap.source())
    assert basemap.customProperty('collar/basemap_zmax') == 19
    watcher.check()
    assert len(probes) == 1
    perth = to_mercator.transform(QgsPointXY(115.86, -31.95))
    watch_canvas.setExtent(
        QgsRectangle(perth.x() - 600, perth.y() - 600, perth.x() + 600, perth.y() + 600)
    )
    watcher.check()
    assert len(probes) == 1
    assert basemap.customProperty('collar/basemap_paused')
finally:
    basemaps.ZoomProbe = real_probe
    watcher.stop()
    watch_canvas.hide()
# User-supplied Esri XYZ sources are left untouched by automatic migration.
user_basemap = QgsRasterLayer(
    'type=xyz&url='
    + __import__('urllib.parse', fromlist=['quote']).quote(basemaps.ESRI_TILES, safe='')
    + '&zmax=17',
    'User imagery',
    'wms',
)
QgsProject.instance().addMapLayer(user_basemap)
user_source = user_basemap.source()
basemaps.restore_esri_basemaps()
assert user_basemap.source() == user_source
QgsProject.instance().removeMapLayer(user_basemap.id())
print('Collar Esri imagery, coverage zoom cap, loopback migration and canvas watcher passed')
print('Runtime: ' + Qgis.QGIS_VERSION)
print(
    'Separate footprint layers, legacy migration, organisation styling, style preservation and optional XYZ basemap passed'
)
iface.setActiveLayer(hole_layer)
hole_layer.selectByIds([next(hole_layer.getFeatures()).id()])
plugin.propose_move()
unload_review = plugin.move_review
basemaps.start_imagery(iface.canvas)
assert basemaps._watcher is not None
plugin.unload()
assert basemaps._watcher is None
assert unload_review.cleaned and plugin.move_review is None
print('Native panel construction and unload passed')
from collar_qgis import network

assert network._error_code('NoError') is not None
probe = network.RequestTask('GET', '/api/v1/me', None, None, None, lambda *_: None)
probe_request = probe._network_request()
assert probe_request.url().toString() == 'https://app.getcollar.io/api/v1/me'
assert probe_request.attribute(
    network._attribute('RedirectPolicyAttribute')
) == network._redirect_policy('ManualRedirectPolicy')

from qgis.PyQt.QtCore import QByteArray


class FakeReply:
    def __init__(self, status=200, content=b'{"ok":true}'):
        self.status = status
        self.body = content

    def attribute(self, attribute):
        return self.status

    def content(self):
        return QByteArray(self.body)


class FakeBlockingRequest:
    NoError = 0
    ErrorCode = type('ErrorCode', (), {'NoError': 0})
    status = 200
    content = b'{"ok":true}'
    outcome = 0

    def get(self, request, force_refresh, feedback):
        assert request.url().toString().startswith('https://app.getcollar.io/api/')
        assert bytes(request.rawHeader(b'Authorization')) == b'Bearer synthetic-test-token'
        if request.url().toString().endswith('/qgis/projects'):
            assert bytes(request.rawHeader(b'X-Organisation-Id')) == b'test-org'
        assert request.attribute(
            network._attribute('RedirectPolicyAttribute')
        ) == network._redirect_policy('ManualRedirectPolicy')
        return self.outcome

    def reply(self):
        return FakeReply(self.status, self.content)


original = network.QgsBlockingNetworkRequest
network.QgsBlockingNetworkRequest = FakeBlockingRequest
try:
    outcomes = []
    task = network.RequestTask(
        'GET',
        '/api/v1/qgis/projects',
        'synthetic-test-token',
        'test-org',
        None,
        lambda result, error: outcomes.append((result, error)),
    )
    assert task.run()
    task.finished(True)
    assert outcomes == [({'ok': True}, None)]
    assert task.token is None and task.result is None and task.callback is None
    cancelled = network.RequestTask(
        'GET', '/api/v1/qgis/projects', 'synthetic-test-token', None, None, lambda *_: None
    )
    cancelled.cancel()
    assert not cancelled.run() and cancelled.token is None
    FakeBlockingRequest.status = 401
    FakeBlockingRequest.content = b'{}'
    FakeBlockingRequest.outcome = 1
    expired = network.RequestTask(
        'GET', '/api/v1/me', 'synthetic-test-token', None, None, lambda *_: None
    )
    assert not expired.run() and expired.http_status == 401 and not expired.connection_error
    assert expired.token is None
    FakeBlockingRequest.status = None
    offline = network.RequestTask(
        'GET', '/api/v1/me', 'synthetic-test-token', None, None, lambda *_: None
    )
    assert not offline.run() and offline.connection_error and offline.http_status is None
    assert offline.token is None
    print(
        'Bounded request completion, cancellation, credential release and redirect rejection passed'
    )
finally:
    network.QgsBlockingNetworkRequest = original
# Browser confirmation waits for secure token storage; rejected grants never show success.
from collar_qgis.auth import BrowserLogin


class FakeSocket:
    def __init__(self, state):
        self.props = {}
        self.data = (
            'GET /callback?code=00000000-0000-0000-0000-000000000000&state='
            + state
            + ' HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n'
        ).encode()
        self.output = b''

    def property(self, key):
        return self.props.get(key)

    def setProperty(self, key, value):
        self.props[key] = value

    def readAll(self):
        data, self.data = self.data, b''
        return data

    def write(self, data):
        self.output += data

    def disconnectFromHost(self):
        pass


browser = BrowserLogin()
browser.state = 'synthetic-state'
browser.verifier = 'synthetic-verifier'
browser.redirect = 'http://127.0.0.1:1234/callback'
grants = []
browser.ready.connect(grants.append)
valid = FakeSocket('synthetic-state')
browser.read(valid)
assert len(grants) == 1 and valid.output == b''
browser.read(valid)
assert len(grants) == 1  # Additional socket data cannot exchange the code twice.
browser.complete(True)
assert b'200 OK' in valid.output and b'Connected successfully' in valid.output
assert b'synthetic-state' not in valid.output and b'synthetic-verifier' not in valid.output
assert b'Content-Security-Policy' in valid.output and b'no-store' in valid.output
invalid = FakeSocket('wrong-state')
browser.read(invalid)
assert len(grants) == 1 and b'400 Bad Request' in invalid.output
assert b'Connected successfully' not in invalid.output
failed = FakeSocket('synthetic-state')
browser.read(failed)
browser.complete(False)
assert (
    b'Connection not completed' in failed.output and b'Connected successfully' not in failed.output
)
browser.stop()
print(
    'Browser callback state validation, single exchange, delayed success and failure pages passed'
)
# Actual disturbance is styled by type and Rehabilitation by status, like Collar Maps.
from qgis.core import QgsRenderContext

from collar_qgis.catalogue import layer_features, rehab_spec


def _area(feature_id, **properties):
    return {
        'type': 'Feature',
        'id': feature_id,
        'geometry': polygon,
        'properties': {'id': feature_id, 'entity_type': 'disturbance', **properties},
    }


actual_rows = [
    _area('d:site', disturbanceType='drill_site', rehabStatus='pending'),
    _area('d:legacy', disturbanceType='drill_pad', rehabStatus='complete'),
    _area('d:track', disturbanceType='access_track', rehabStatus='in_use'),
    _area('d:other', disturbanceType='other', rehabStatus='retained'),
    _area('d:none', disturbanceType='other'),
]
disturbance_spec = {
    'id': 'disturbance',
    'entityType': 'disturbance',
    'geometry': 'MultiPolygon',
    'source': '/api/v1/qgis/projects/style-project/operational?layer=disturbance',
}
custom_map_style = {
    'mapStyle': {'layers': {'disturbance': '#123abc', 'disturbanceOutline': '#abcdef'}}
}
actual_layer = create_layer(
    'Actual disturbance',
    'MultiPolygon',
    layer_features(disturbance_spec, actual_rows),
    'test-org',
    'style-project',
    'disturbance',
    False,
    style=custom_map_style,
)
rehab_layer = create_layer(
    'Rehabilitation',
    'MultiPolygon',
    layer_features(rehab_spec(disturbance_spec), actual_rows),
    'test-org',
    'style-project',
    'rehab',
    False,
)
assert rehab_layer.featureCount() == 4, rehab_layer.featureCount()


def _symbol_colours(layer):
    renderer = layer.renderer().clone()
    context = QgsRenderContext()
    renderer.startRender(context, layer.fields())
    colours = {}
    for feature in layer.getFeatures():
        # symbolsForFeature also lists the ELSE rule (only a real render skips it), so the
        # first entry is the matched value rule, or the ELSE symbol when nothing matched.
        symbols = renderer.symbolsForFeature(feature, context)
        assert symbols, feature['id']
        colours[feature['id']] = (symbols[0].color().name(), symbols[0].color().alphaF())
    renderer.stopRender(context)
    return colours


actual_colours = _symbol_colours(actual_layer)
assert actual_colours['d:site'][0] == '#123abc', actual_colours
assert actual_colours['d:legacy'][0] == '#123abc', actual_colours
assert actual_colours['d:track'][0] == '#c17a28', actual_colours
assert actual_colours['d:other'][0] == '#8d6e4a', actual_colours
assert abs(actual_colours['d:track'][1] - 0.24) < 0.01, actual_colours
rehab_colours = _symbol_colours(rehab_layer)
assert rehab_colours == {
    'd:site': ('#d9c8a9', rehab_colours['d:site'][1]),
    'd:legacy': ('#3d6b4f', rehab_colours['d:legacy'][1]),
    'd:track': ('#c4a35a', rehab_colours['d:track'][1]),
    'd:other': ('#8a8175', rehab_colours['d:other'][1]),
}, rehab_colours
assert all(abs(alpha - 0.45) < 0.01 for _, alpha in rehab_colours.values())
style_tree = QgsProject.instance().layerTreeRoot()
disturbance_group = style_tree.findLayer(actual_layer.id()).parent()
assert disturbance_group.name() == 'Disturbance', disturbance_group.name()
assert [
    node.layer().customProperty('collar/category') for node in disturbance_group.findLayers()
] == [
    'disturbance',
    'rehab',
]
assert rehab_layer.readOnly()
hole_legend = {item.value(): item.label() for item in hole_layer.renderer().categories()}
assert hole_legend['ready'] == 'Drill Ready' and hole_legend['rehab_required'] == 'Rehab Pending'
# Tracks use the same rule-based ELSE fallback (QGIS API: Rule.setIsElse).
track_layer = create_layer(
    'Tracks',
    'LineString',
    [
        {
            'type': 'Feature',
            'id': 't1',
            'geometry': {'type': 'LineString', 'coordinates': [[121, -30], [121.01, -30.01]]},
            'properties': {
                'id': 't1',
                'revision': 1,
                'kind': 'managed_tracks',
                'name': 'Haul road',
                'type': 'haul_road',
                'stage': 'proposed',
                'status': 'published',
                'editable': True,
            },
        }
    ],
    'test-org',
    'style-project',
    'managed_tracks',
    True,
    style={'trackStyles': {'haul_road': {'color': '#225588', 'width': 4}}},
)
track_colours = _symbol_colours(track_layer)
assert track_colours['t1'][0] == '#225588', track_colours
assert any(rule.isElse() for rule in track_layer.renderer().rootRule().children())
QgsProject.instance().removeMapLayers([actual_layer.id(), rehab_layer.id(), track_layer.id()])
print('Disturbance type, rehabilitation status and track styling passed')
# KMZ cloud layers: multi-part tracks draw, and KML folders load as separate layers.
from qgis.core import QgsWkbTypes

from collar_qgis.layers import create_layer as _create

kmz_source = '/api/v1/qgis/projects/test-project/cloud/kmz'
kmz = {
    'type': 'FeatureCollection',
    'features': [
        {
            'type': 'Feature',
            'properties': {'name': 'SC001', 'collarFolder': 'Stage 1'},
            'geometry': {'type': 'Point', 'coordinates': [121, -30]},
        },
        {
            'type': 'Feature',
            'properties': {'name': 'Stage 1 track', 'collarFolder': 'Stage 1'},
            'geometry': {
                'type': 'GeometryCollection',
                'geometries': [
                    {'type': 'LineString', 'coordinates': [[121, -30], [121.01, -30.01]]},
                    {'type': 'LineString', 'coordinates': [[121.02, -30], [121.03, -30.01]]},
                ],
            },
        },
        {
            'type': 'Feature',
            'properties': {'name': 'Stage 2 track', 'collarFolder': 'Stage 2'},
            'geometry': {'type': 'LineString', 'coordinates': [[121, -30.1], [121.01, -30.11]]},
        },
    ],
}
# A 0.5.0 install made an undrawable GeometryCollection layer for the tracks.
old_tracks = _create(
    'Scorpion KMZ · GeometryCollection',
    'GeometryCollection',
    [],
    'test-org',
    'test-project',
    'cloud:kmz',
    False,
)
old_tracks.setCustomProperty('collar/source', kmz_source)
operational_call = plugin.call
plugin.call = lambda method, path, body, callback, **kwargs: (
    callback(kmz)
    if path == kmz_source
    else operational_call(method, path, body, callback, **kwargs)
)
plugin.refresh()
assert old_tracks.customProperty('collar/legacy_archived')
cloud = {
    layer.name(): layer
    for layer in connected_layers('test-org', 'test-project')
    if layer.customProperty('collar/category') == 'cloud:kmz'
}
assert set(cloud) == {'Stage 1 · Points', 'Stage 1 · Lines', 'Stage 2'}, set(cloud)
stage_one = cloud['Stage 1 · Lines']
assert QgsWkbTypes.geometryType(stage_one.wkbType()) == QgsWkbTypes.GeometryType.LineGeometry
assert stage_one.renderer() is not None
[track] = list(stage_one.getFeatures())
assert track.geometry().constGet().numGeometries() == 2
kmz_group = QgsProject.instance().layerTreeRoot().findLayer(stage_one.id()).parent()
assert kmz_group.name() == 'Scorpion KMZ' and kmz_group.customProperty('collar/folder_group')
assert kmz_group.parent().name() == 'Project layers', kmz_group.parent().name()
assert [node.layer().name() for node in kmz_group.findLayers()] == [
    'Stage 1 · Points',
    'Stage 1 · Lines',
    'Stage 2',
]
plugin.refresh()
assert all(layer.featureCount() == 1 for layer in cloud.values())
assert (
    len(
        [
            layer
            for layer in connected_layers('test-org', 'test-project')
            if layer.customProperty('collar/category') == 'cloud:kmz'
        ]
    )
    == 3
)
plugin.call = operational_call
print('KMZ folders and multi-part tracks passed')


# Cloud layers use the colour, widths, opacity and labels set on the layer in Collar Maps.
def symbol_colour(layer):
    return layer.renderer().symbol().color().name()


# Layers migrated without a Collar style fall back to the Maps default purple.
assert symbol_colour(stage_one) == '#7c3aed', symbol_colour(stage_one)
yellow_spec = {
    'id': 'cloud:yellow',
    'name': 'Yellow KMZ',
    'editable': False,
    'scope': 'project',
    'source': '/api/v1/qgis/projects/test-project/cloud/yellow',
    'style': {
        'color': '#FACC15',
        'fillOpacity': 0.3,
        'lineWidth': 2.5,
        'pointRadius': 6,
        'labelField': 'Name',
    },
    'opacity': 0.8,
}
square = [[121, -30], [121.01, -30], [121.01, -30.01], [121, -30.01], [121, -30]]
yellow_features = [
    {
        'type': 'Feature',
        'properties': {'name': 'Pad A', 'collarFolder': 'Pads'},
        'geometry': {'type': 'Polygon', 'coordinates': [square]},
    },
    {
        'type': 'Feature',
        'properties': {'name': 'Track A', 'collarFolder': 'Tracks'},
        'geometry': {'type': 'LineString', 'coordinates': [[121, -30], [121.02, -30.02]]},
    },
    {
        'type': 'Feature',
        'properties': {'name': 'Bore A', 'collarFolder': 'Bores'},
        'geometry': {'type': 'Point', 'coordinates': [121.005, -30.005]},
    },
]
shape_names = {0: 'Point', 1: 'LineString', 2: 'Polygon'}
yellow = {
    shape_names[layer.geometryType()]: layer
    for layer in plugin.install(yellow_spec, yellow_features)
}
assert set(yellow) == {'Polygon', 'LineString', 'Point'}, set(yellow)
pad_symbol = yellow['Polygon'].renderer().symbol()
assert pad_symbol.color().name() == '#facc15'
assert abs(pad_symbol.color().alphaF() - 0.3) < 0.01
assert pad_symbol.symbolLayer(0).strokeColor().name() == '#facc15'
assert abs(pad_symbol.symbolLayer(0).strokeWidth() - 2.5) < 0.01
line_symbol = yellow['LineString'].renderer().symbol()
assert line_symbol.color().name() == '#facc15' and abs(line_symbol.width() - 2.5) < 0.01
point_symbol = yellow['Point'].renderer().symbol()
assert point_symbol.color().name() == '#facc15' and abs(point_symbol.size() - 12) < 0.01
for part in yellow.values():
    assert abs(part.opacity() - 0.8) < 0.01
    assert part.labelsEnabled() and part.labeling().settings().fieldName == 'name'
# Apply Collar styling picks up a colour changed in Collar for every folder layer at once.
from qgis.PyQt.QtWidgets import QMessageBox

recoloured = dict(yellow_spec, style={'color': '#22c55e'}, opacity=1)
plugin.call = lambda method, path, body, callback, **kwargs: callback(
    {'mapStyle': {}, 'featureStyles': {}, 'trackStyles': {}, 'layers': [recoloured]}
)
real_question = QMessageBox.question
QMessageBox.question = staticmethod(lambda *args, **kwargs: QMessageBox.StandardButton.Yes)
try:
    iface.setActiveLayer(yellow['Point'])
    plugin.apply_collar_style()
finally:
    QMessageBox.question = real_question
    plugin.call = operational_call
for part in yellow.values():
    assert symbol_colour(part) == '#22c55e', (part.name(), symbol_colour(part))
    assert abs(part.opacity() - 1) < 0.01 and not part.labelsEnabled()
assert abs(yellow['Polygon'].renderer().symbol().color().alphaF() - 0.18) < 0.01
for part in yellow.values():
    QgsProject.instance().removeMapLayer(part.id())
print('Cloud layer Collar colours, opacity, labels and Apply Collar styling passed')
# The project area for a basemap comes from connected project layers; an unreadable layer
# is left out (and logged without details) instead of breaking the whole extent.
from collar_qgis import basemaps as basemap_module

area = basemap_module.project_vector_extent('test-org', 'test-project')
assert area is not None and area.xMinimum() >= 120 and area.yMaximum() <= -29, area.toString()


class BrokenLayer:
    def type(self):
        raise RuntimeError('wrapped C/C++ object has been deleted')


wgs84_crs = QgsCoordinateReferenceSystem('EPSG:4326')
assert basemap_module._layer_wgs84_extent(BrokenLayer(), 'test-project', wgs84_crs) is None
globals_layer = next(iter(cloud.values()))
globals_layer.setCustomProperty('collar/scope', 'organisation')
assert basemap_module._layer_wgs84_extent(globals_layer, 'test-project', wgs84_crs) is None
assert basemap_module._layer_wgs84_extent(globals_layer, None, wgs84_crs) is not None
globals_layer.setCustomProperty('collar/scope', 'project')
print('Basemap project area skips global and unreadable layers passed')
iface.canvas.setLayers([])
iface.canvas.close()
iface.canvas.deleteLater()
from qgis.PyQt.QtCore import QCoreApplication, QEvent

QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
QgsProject.instance().clear()
app.exitQgis()
