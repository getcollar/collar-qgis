# Collar for QGIS

Native QGIS plugin for Collar drilling and exploration projects.

## Install

1. Use QGIS 3.40 or later (Windows, macOS or Linux).
2. Install from the [QGIS Plugin Repository](https://plugins.qgis.org/) when listed, or via **Plugins → Manage and Install Plugins → Install from ZIP** using a trusted release build.
3. Enable **Collar for QGIS**, then open **Vector → Collar → Collar for QGIS**.

No pip packages are required. An active Collar organisation account is required.

## Quick start

1. Choose **Connect to Collar** and sign in in your browser.
2. Select an organisation and project, then **Load layers**.
   Optional basemaps (Esri World Imagery, Esri World Topographic, OpenStreetMap) load
   through Collar while you are signed in and stay within the project area
   (default 25 km buffer, at most 50 km).
3. Edit supported layers with normal QGIS tools, save the project, then **Sync changes to Collar**.
   Publish categories include Work areas, Hazards, Boundaries, Annotations, Markers / POIs and Tracks.
   The layer tree mirrors Maps: **Drill holes**, **Disturbance**, **Project layers**,
   and organisation-wide **Collar · Global layers** (nested by shared group name).
   Actual disturbance is coloured by type (drill site, access track, other), and an
   optional read-only **Rehabilitation** layer colours footprints by rehab status.
   Organisation-shared tracks stay in the Tracks layer (not the Global layers group).
   Visibility, disturbance exclusion, planned disturbance and POW/SDP links are
   visible read-only — edit sharing and planning in Collar Maps. Proposed tracks
   draw dashed so they are distinct from actual.
4. Use **Publish to Collar** for prepared vectors or GeoTIFF imagery.
   After a connection timeout, automatic refresh pauses until you refresh or reconnect.

Full usage guides:

- https://getcollar.io/support/maps/collar-for-qgis
- https://getcollar.io/support/maps/qgis-sync-and-publish
- https://getcollar.io/integrations/qgis

## Licence

GNU General Public License v2 or later. See `LICENSE` in this folder.
