# Interface images

The opening screen and the app's symbol are drawn in code (`js/dom.js` `brandMark`, `js/splash.js`,
`css/app.css`), so they animate and follow the language. The only image file the interface uses is
the maker's logo, because a logo is not redrawn.

| File | Used on | Format | Size |
|---|---|---|---|
| `maker-logo.png` | Opening screen, bottom centre, after "by" | PNG, transparent background, one cream colour | about 480 px wide (it is shown about 110 px wide, so this is sharp on Retina screens) |

If the file is missing or cannot be read, the opening screen shows the words "B&Y Beyond" instead,
in the same place and size. Nothing else changes.

The Dock icon is not here: `scripts/make_icon.sh <1024 x 1024 PNG>` turns the icon into
`assets/icon.icns`, which `scripts/install.sh` puts in the app.
