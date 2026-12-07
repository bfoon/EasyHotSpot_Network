# EasyHotSpot logo files

The SVGs are the source; the PNGs under `android/res` and `ios/` are made from them and copied into the
platform folders by `tool/configure_platforms.py`.

| File | Used for |
|---|---|
| `icon-rounded.svg` | Android launcher icon (older phones), splash logo |
| `icon-square.svg` | iPhone app icon (iOS rounds the corners itself; no transparency) |
| `adaptive-fg.svg` / `adaptive-bg.svg` | Android 8+ adaptive icon, Android 12+ splash |
| `adaptive-mono.svg` | Android 13 themed (monochrome) icon |
| `store-icon-512.png` | Play Store / website |

Render again after editing (needs `rsvg-convert` and ImageMagick):

```bash
cd mobile/branding
for d in mdpi:48:108:160 hdpi:72:162:240 xhdpi:96:216:320 xxhdpi:144:324:480 xxxhdpi:192:432:640; do
  IFS=: read n l a s <<<"$d"
  rsvg-convert -w $l -h $l icon-rounded.svg -o android/res/mipmap-$n/ic_launcher.png
  rsvg-convert -w $a -h $a adaptive-fg.svg  -o android/res/mipmap-$n/ic_launcher_foreground.png
  rsvg-convert -w $a -h $a adaptive-bg.svg  -o android/res/mipmap-$n/ic_launcher_background.png
  rsvg-convert -w $a -h $a adaptive-mono.svg -o android/res/mipmap-$n/ic_launcher_monochrome.png
  rsvg-convert -w $a -h $a adaptive-fg.svg  -o android/res/drawable-$n/splash_icon.png
  rsvg-convert -w $s -h $s icon-rounded.svg -o android/res/drawable-$n/splash_logo.png
done
for px in 20 29 40 58 60 76 80 87 120 152 167 180 1024; do
  rsvg-convert -w $px -h $px icon-square.svg | convert - -alpha remove -alpha off ios/AppIcon/Icon-$px.png
done
```

The in-app logo is drawn in code (`lib/brand.dart`), so it stays sharp at any size.
