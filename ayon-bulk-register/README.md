# ayon-bulk-register

`register_local_publishes.py` registers folders such as `<ASSET_SRC_ROOT>/<NAME>/publish/usd/usdAsset/vNNN` as AYON
products, versions and representations. Dry run by default, `--apply` writes. Configure with `AYON_PROJECT`,
`ASSET_SRC_ROOT`, `STUDIO_PROJECTS_ROOT` and the usual `AYON_SERVER_URL` / `AYON_API_KEY`.
Written for our folder layout and task names (Lookdev, Texture): adapt before use.
