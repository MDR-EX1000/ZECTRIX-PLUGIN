# Slogan Font

`NotoSansSC-Slogan-Medium.otf` is a glyph subset of
`NotoSansCJKsc-Medium.otf` from the official Noto CJK project. It contains
the characters required by `CHINESE_SLOGANS` in `usage_image.py`.

Source:

```text
https://github.com/notofonts/noto-cjk/blob/Sans2.004/Sans/OTF/SimplifiedChinese/NotoSansCJKsc-Medium.otf
```

To refresh the subset after changing the slogans, download the source font
above and run from the repository root with `fonttools` installed:

```bash
pyftsubset /path/to/NotoSansCJKsc-Medium.otf \
  --text="$(python3 -c 'from usage_image import CHINESE_SLOGANS; print("".join(CHINESE_SLOGANS), end="")')" \
  --output-file=assets/fonts/NotoSansSC-Slogan-Medium.otf --name-IDs='*'
```

The font is distributed under the SIL Open Font License 1.1. See `OFL.txt`.

The renderer checks fonts in this order:

1. `SLOGAN_FONT_FILE`
2. `assets/fonts/NotoSansSC-Slogan-Medium.otf`
3. `assets/fonts/msyh.ttc`
4. `assets/fonts/msyhbd.ttc`

The Microsoft YaHei files are intentionally not included. If a locally
licensed copy is available, it can be placed at one of the paths above
without changing the code.
