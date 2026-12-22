# Third-party code served by Ratebird

Used only by the bill reader (`billscan.js`). Served from this site so a visitor's bill never leaves their device and no outside server is contacted.

| Folder | Package | Version | License |
|---|---|---|---|
| `ocr/tesseract.min.js`, `ocr/worker.min.js` | [tesseract.js](https://github.com/naptha/tesseract.js) | 7.0.0 | Apache-2.0 |
| `ocr/tesseract-core-*-lstm.wasm.js` | [tesseract.js-core](https://github.com/naptha/tesseract.js-core) | 7.0.0 | Apache-2.0 |
| `ocr/eng.traineddata.gz` | [@tesseract.js-data/eng](https://www.npmjs.com/package/@tesseract.js-data/eng) (tessdata_best int) | 1.0.0 | Apache-2.0 |
| `heic/heic-to.js` (IIFE build) | [heic-to](https://github.com/hoppergee/heic-to) (libheif) | 1.6.7 | LGPL-3.0 (unmodified; see `heic/LICENSE`) |
| `pdfjs/` | [pdfjs-dist](https://github.com/mozilla/pdf.js) legacy build | 6.5.438 | Apache-2.0 |

To update: `npm pack` each package and copy the same files.
