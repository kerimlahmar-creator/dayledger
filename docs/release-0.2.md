# Dayledger 0.2.0

The first build answered gaming-versus-coding questions using five services. This release adds ways to inspect the records behind an answer, connect other tools and control how long data stays on disk.

| Area | Included in 0.2 |
| --- | --- |
| Developer workspace | A locally bundled Primer interface, sidebar navigation, links from the dashboard to API routes, SQL and GraphQL consoles, documented REST endpoints and a source-scoped MCP stdio server. |
| Collection | Six live adapters including local ActivityWatch, export importers across media, computer use, health, location and bank CSVs, manual entries, watched files and hourly sync with provider backoff. |
| Analysis | Recorded coding and gaming duration, music heard while coding, sleep/coding comparisons, correlations across completed days, streaks, anomaly alerts and weekly recaps. Local Ollama integration is optional. |
| Visualization | A timeline scrubber synchronized with music, code, games and location, offline map and photo pins, per-activity heatmaps and downloadable year-in-review pages. |
| Control | Password-unlocked SQLCipher live vaults, migration for existing profiles, per-source retention and forget, JSON/CSV export, and a separate sharing process that requires selected fields. |
| Extensions | Two bundled installable connector manifests, a Python entry-point SDK, opt-in automation destinations, embeddable SVGs and mutual comparison exports. |
| Packaging | A non-root Docker image, one-command demo, persistent live volume, source-level tests and a synthetic demo recording. |

### Measurement and release coverage

The demo and test fixtures are synthetic. Live data coverage depends on authorization, provider visibility, available export formats and sync frequency. Steam estimates playtime from successive observations. GitHub counts commits separately from coding time. Statistical comparisons describe observed associations and report their sample sizes.

A self-hosted install can use the local catalog immediately. Third-party Python connectors are reviewed and installed by the operator. Public directory hosting and public distribution are separate from this private repository release.

### Related projects

[HPI](https://github.com/karlicoss/HPI) exposes personal data sources as Python modules. [Dogsheep](https://dogsheep.github.io/) builds tools around SQLite and Datasette. [Exist](https://exist.io/) connects personal activity data with pattern analysis, and [Gyroscope](https://gyrosco.pe/) presents health and activity tracking. Dayledger's specific combination is one local ledger exposed through a dashboard, SQL, GraphQL, REST and a source-scoped MCP server.
