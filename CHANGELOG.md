# Changelog

All notable changes to Collar for QGIS are recorded here. Version numbers match
`collar_qgis/metadata.txt`.

## 0.5.2

This version lines the plugin up with current Collar Maps and the live map
service. Sign in as usual; if your account uses two-step verification, complete
it in the browser when you connect.

- **Esri maps through Collar.** World Imagery and World Topographic now load
  while you are signed in, through Collar — the same path as the web and field
  apps. There is no map key stored in QGIS. OpenStreetMap is unchanged. Signing
  out, or an expired session, pauses Esri maps until you connect again. If Esri
  is turned off for your organisation, choose OpenStreetMap.
- **Project area only.** Basemaps stay around the selected project. The buffer
  around that area is **25 km** by default, and you can raise it to **50 km**.
  Australia-wide and state-wide options are gone. Older projects that used those
  scopes stay hidden until you add a basemap again.
- **Credits.** Esri maps use Collar's current "Powered by Esri" wording,
  including Vantor on imagery.
- **Existing QGIS projects.** Direct Esri layers and older Collar basemap layers
  switch to the new Collar map URLs when you refresh or add a basemap again.
- **Connect after expiry.** If your session expires, Connect is ready
  immediately so you can sign in again.
- **Refreshing layers.** Large working copies refresh more reliably.

## 0.5.1

- Pass the QGIS plugin repository security scan, which blocked 0.5.0. Bandit
  flagged two `try`/`except`/`continue` blocks in the basemap project-area code
  (B112). The extent of each layer is now read in its own function that leaves out
  a layer it cannot read and logs that without layer details, so a single
  unreadable or untransformable layer still cannot stop the basemap from being
  scoped. No other behaviour changes; everything listed under 0.5.0 below ships
  in this version.

## 0.5.0

- Actual disturbance is coloured by type like Collar Maps: drill site footprints
  use the organisation disturbance colours (older `drill_pad` values included),
  access track footprints `#c17a28` and other disturbance `#8d6e4a`. Layers loaded
  by an earlier build keep their styling until **Apply Collar styling**.
- New optional read-only **Rehabilitation** layer under **Disturbance**, derived
  from the Actual disturbance source. It shows footprints with a rehab status,
  coloured In use, Pending, In progress, Complete or Retained like the Maps
  Rehabilitation view. Unchecked by default.
- Drill hole legend labels match Maps (**Drill Ready**, **Rehab Pending**).
- Fix Tracks styling: the rule-based fallback now uses the QGIS API
  `Rule.setIsElse`, so loading a Tracks layer no longer raises an error.
- Stop automatic refresh while the connection is unavailable so timeout/413
  failures no longer retry every refresh interval. Layers with missing or
  duplicate `client_key` values are treated as dirty and skipped instead of
  raising a Python error from the idle refresh timer.
- Raise snapshot GET timeouts, surface clearer 413/timeout messages, and skip
  failed layers within a load/refresh pass instead of restarting the whole batch.
- Align publish categories with current Collar kinds: Work areas, Hazards,
  Boundaries, Annotations, Markers / POIs, Other, plus managed Tracks.
- Migrate legacy clearing/rehab local categories to Work areas on load/refresh.
- Layer tree mirrors Collar Maps categories: project layers nest under
  **Drill holes**, **Disturbance** (proposed pads/sumps + actual disturbance) and
  **Project layers**; organisation-wide cloud vectors sit under
  **Collar · Global layers** (nested by shared group name) and stay across projects.
  Operational labels use **Drill holes** / **Actual disturbance**.
- Tracks snapshots expose read-only Maps planning fields for inspection:
  `visibility`, `disturbanceExcluded`, `plannedDisturbance`, `programId`,
  POW/SDP codes (`approvals` / `clearances`), `lengthM` and `fulfilled`.
  Organisation-wide sharing and disturbance planning stay managed in Collar Maps;
  QGIS sync still only sends name, notes, type, stage, status and width.
  Proposed tracks render dashed (by stage); type/stage/status use value maps.
- Basemap choices: Esri World Imagery, Esri World Topographic, OpenStreetMap.
  Add basemap always opens the options dialog (provider, scope, buffer).
  Load layers applies saved basemap defaults without reopening that dialog.
- Project-area basemaps use Collar project bounds from the API (holes + spatial
  features) plus the buffer, instead of defaulting to Australia. Changing project
  and loading again replaces the existing Collar basemap for the new extent.
- Geographic scope also supports Australia or individual states/territories.
  Raises XYZ `zmin` and zooms the canvas so the full world tile pyramid is not
  loaded by default.
- Esri World Imagery now loads straight from Esri through the QGIS XYZ provider,
  as fast as an Esri XYZ layer added by hand. The local imagery server used for
  close-zoom fallback is gone: it handled tiles one connection at a time,
  re-encoded them as larger PNGs and turned away requests beyond eight at once,
  which made panning slow and left tiles blank. Instead the plugin asks Esri which
  close zoom levels exist for the project area (and, once zoomed in, the area in
  view) and caps the layer there, so QGIS enlarges the deepest real imagery rather
  than showing "Map data not yet available" tiles. Layers added by an earlier
  build switch over automatically. (0.5.2 loads Esri through Collar instead.)
- Fix KML/KMZ tracks that did not draw: a track made of several pieces
  (a KML MultiGeometry, loaded as a GeometryCollection) created a QGIS layer with
  no drawable geometry type. Cloud vector layers now split collections into
  standard geometries and use one type per shape (points, multi-lines,
  multi-polygons), so single and multi-part features share a layer.
- Cloud layers uploaded from KML/KMZ keep their folders: each folder loads as its
  own layer per shape (for example **Stage 1 · Lines**), grouped under the cloud
  layer's name, matching the folder sub-layers in Collar Maps and the field app.
  Upload the KMZ again in Collar Maps (**Replace source**) to add folders to a
  layer imported before this release.
- Cloud layers loaded by an earlier build move to the new layout on the next
  refresh. The old layers are kept, hidden, under **Previous cloud layers**.
- Cloud layers use the colour set in Collar Maps, with its fill opacity, line
  width, point size, layer opacity and label field, across every folder layer.
  Previously they all loaded in a generic grey-blue. Layers already in a project
  update with **Apply Collar styling**, which restyles all of that layer's folders.

## 0.4.4

- Set the QGIS Plugin Manager `experimental` flag to `False` so this stable
  Beta release is no longer titled **Experimental** by QGIS.

## 0.4.3

- Use the scoped `QgsVectorFileWriter.WriterError` and
  `QgsVertexMarker.IconType` enums required by QGIS 4 / Qt 6 plugin checks.

## 0.4.2

- Route API and optional imagery requests through QGIS networking so system and
  QGIS proxy settings are respected.
- Place the primary plugin action in the QGIS Vector menu.
- Add automated style checks and a fictional minimal GeoJSON contributor fixture.
- Record completed Windows, macOS and Linux validation for the Beta release.

## 0.4.1

- Product status is now **Beta**. The QGIS Plugin Manager `experimental=True`
  flag remains enabled until a deliberate stable release.
- Rename standalone polygons to **Work areas** (`work_area`).

## 0.4.0

- Two-way managed **Tracks** sync for authorised create/edit users.
- Viewers continue to see published tracks read only.
- Discovery no longer offers legacy Track / Access tracks spatial categories.

## 0.3.2

- Closer-zoom Esri imagery fallback that matches Collar's missing-tile behaviour.
- In-place upgrade for Collar-managed Esri layers.

## 0.3.1

- Propose hole move review overlay with temporary canvas graphics.
- Hole label outlines aligned with Collar's outline rule.

## 0.3.0

- Dock account display, sign-out and Settings window.
- Separate operational layers (holes, pads, sumps, disturbance).
- Optional Esri imagery basemap when loading project layers.
- Collar styling action for selected layers.

## 0.2.0

- Organised layer discovery and organisation map styling.

## 0.1.0

- Initial experimental preview: browser sign-in, project layers, reviewed sync and publishing.
