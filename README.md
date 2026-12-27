# Lucid Text Marketplace

Browse themes and editor color schemes in **Tools → Plugin Manager → Marketplace**. Choose a theme, review its package, then select **Install**. In **Installed**, choose **Use Theme** to preview it. Apply or cancel the appearance change in Settings.

| Theme | Appearance | Package |
| --- | --- | --- |
| Lagoon | Deep teal with amber keywords | [Download](catalog/palette.lagoon-1.0.0.lucidplugin) |
| Linen | Warm white with plum keywords | [Download](catalog/palette.linen-1.0.0.lucidplugin) |
| Mulberry | Deep aubergine with mint strings | [Download](catalog/palette.mulberry-1.0.0.lucidplugin) |

The [public catalog](https://raw.githubusercontent.com/qigao/lucid-marketplace/main/catalog/index.json) and the versioned packages beside it can also be mirrored as one directory. For manual installation, use the gear menu and **Install from Package…**.

## Publish a theme

1. Copy a folder in `plugins/`. Use a unique lowercase `publisher.name` folder and matching plugin ID. Reserve `lucid.*` for built-in packages.
2. Set the name, description and three-part version in `plugin.toml`. Set the author and release notes in `listing.toml`. Use API `2.0.0`, an empty capabilities array, and only theme and color scheme contributions. Include only files you have permission to publish.
3. Use Python 3.11 or newer to build the catalog. With the Lucid Text authoring tool on PATH, run the native checks too.

```sh
python scripts/build.py --out catalog --checker lucid-plugin
python scripts/test_build.py -v
```

Omit `--checker lucid-plugin` for a Python-only build. It verifies the listing and archive structure. The native checker also parses theme and color scheme definitions.

4. Submit the source and generated catalog changes in one pull request. Increment the version for each release. Keep older archives unchanged so cached catalogs can continue to use them.

## Distribution

The catalog uses schema `lucid-marketplace-v1`. Each entry describes one current version, its author, release notes, visual style, optional five-color preview, archive filename and SHA-256. Every package is a deterministic ZIP containing its manifest and declared theme resources. Executable extensions are outside this catalog.

CI rebuilds the published files, compares their bytes with the committed catalog and uploads the current distribution as a workflow artifact. Merging the reviewed files into `main` publishes the catalog. The repository does not require a server or database.
