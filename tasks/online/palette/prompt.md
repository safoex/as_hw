Finish a command-line design token previewer. Use Python 3.12 standard library
only. Download `fetch colors.tgz > colors.tgz` in the workspace and keep it for
offline use. This is the color-name 1.1.4 npm archive at
https://registry.npmjs.org/color-name/-/color-name-1.1.4.tgz .

1. In `swatches.py`, implement `names(path)`. Read the RGB table from
   `package/index.js` in that archive without executing JavaScript. Return
   a dictionary from every lowercase CSS name (including aliases) to a list
   of three integers. Other archives may use the same format.
2. Implement `render(rows, table)` returning an SVG string. Each row has
   string `label` and `color`. Accept case-insensitive CSS names in table,
   #RGB and #RRGGBB, trimming surrounding whitespace on color only. Reject
   any other color with ValueError. Match the closest name by minimum sum of
   squared differences in the three 8-bit channels. Break ties by the
   lexicographically smallest name, even for named input.
3. For each original swatch choose black or white text by the higher contrast
   ratio, with black winning a tie. For each sRGB channel c scaled to 0..1,
   use linear value c/12.92 when c <= 0.04045, otherwise
   ((c+0.055)/1.055)^2.4. Luminance L is 0.2126R + 0.7152G + 0.0722B in
   linear values. Ratios are (L+0.05)/0.05 for black and 1.05/(L+0.05) for white.
4. Use the SVG namespace http://www.w3.org/2000/svg and integer dimensions
   width 480 and height 32 times the number of rows. For each row in input order,
   emit one direct child `g` containing a `rect` (x 0, y 32*i for zero-based i,
   width 480, height 32, fill original normalized lowercase #rrggbb) followed by
   `text` (x 8, y 32*i+21, fill #000000 or #ffffff) containing exactly
   `LABEL | #rrggbb | nearestname`. Ensure valid XML for user labels.
5. `python3 swatches.py INPUT.json OUTPUT.svg` reads a UTF-8 array such as
   `theme.json` and uses the downloaded colors. On invalid color exit 2 with
   an error message on stderr, leaving any existing output untouched.

Try the example and check malformed color handling. Grading is offline.
