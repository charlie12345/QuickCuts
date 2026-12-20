# Bundled asset provenance and license evidence

This file records what is known about bundled media, icons, and fonts from the
repository contents and the original local project action records. It is
evidence, not legal clearance. Where upstream origin or rights could not be
independently verified, that uncertainty is flagged rather than filled in.
No private session identifiers are recorded here.

## Recorded file hashes

| Path | Bytes | SHA-256 | Recorded origin / evidence | Uncertainty |
| --- | ---: | --- | --- | --- |
| `public/demo/demo-short.mp4` | 928864 | `71f9c6f2dca0becb28365a8c635ab4e58271daac0f674f95cc46e8e6a95f872a` | Generated locally with the FFmpeg `lavfi` gradients command recorded in `docs/superpowers/plans/2026-12-14-clipforge-frontend.md` (Step 4, lines 280–283): a 540×960, 90 s, 24 fps H.264 silent gradient clip. No external footage or audio was used. `ffprobe` reports H.264 video, 540×960, 90.0 s. | The command has no fixed seed, so a regenerated file's hash may vary. Authorship and rights are **not independently verified**; treat as a project-generated synthetic asset and confirm before public distribution or replace with a newly generated asset with recorded provenance. |
| `public/quickcuts-icon.svg` | 951 | `beeec94c5233a9bf55b41c3a56fb875e511a91eb839aaa6666790bcc0e04c492` | Authored as inline SVG shapes in the original local project action record; the extracted SVG bytes have the same SHA-256 as the current file. Contains only local SVG shapes/gradients and no embedded third-party artwork. | No separate contributor license record or design-source file is recorded. Authorship and rights are **not independently verified**; do not assert ownership beyond the project's `AGPL-3.0-only` repository license. |
| `backend/clipforge_backend/assets/InterVariable.ttf` | 122640 | `21713fdeca46a51327506b818f29ff813a9c647ef212b3938676e82466c9a910` | Produced locally from the locked `@fontsource-variable/inter` 5.3.2 package file `node_modules/@fontsource-variable/inter/files/inter-latin-wght-normal.woff2` (SHA-256 `7607354f1c7c3affaa83d5efbc70b35528d5f4a9d2976f5537c21a5ffc9caa90`) using `fontTools.ttLib.TTFont` with `flavor=None` and `save`; the bundled `head.modified` timestamp was set to reproduce the bundled file byte for byte. `licenses/Inter.txt` carries the SIL Open Font License 1.1 notice and names The Inter Project Authors (`https://github.com/rsms/inter`). | The exact upstream Inter release corresponding to the fontsource subset was not independently verified against an upstream archive. Confirm the source package and retain `licenses/Inter.txt`. |
| `backend/clipforge_backend/assets/DejaVuSansMono.ttf` | 343140 | `a54dca07c76d6289e717e75e0a58c0128f6d7269ef3faf76417c9d7d3bba37ab` | Copied locally from `/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf`; the SHA-256 matches the local `fonts-dejavu-core` 2.37-8build1 package. `licenses/DejaVu.txt` carries the Bitstream Vera license and DejaVu public-domain change notice. | The exact upstream source package/version for that distribution build was not independently verified beyond the local package match. Confirm the file and retain `licenses/DejaVu.txt`. |
| `docs/screenshots/import.png` | 355200 | `3bf9232c1c5d6acd72e0ed44e106bd2ac43c2ffb7333c790f63ebeff02b855e3` | Captured from QuickCuts' own UI under `AGPL-3.0-only` using an isolated temporary profile and the built production frontend. Shows the Import screen with the AGPL-3.0-only licenses/source link, engine status, DropZone, caption style picker with live caption preview, length picker, and count control. No personal media, paths, or credentials are shown. | UI screenshot only; regenerate if the interface changes. |
| `docs/screenshots/results.png` | 160490 | `707f1b86e1508fe462f89954aa61f0a6de4d6f0bda9fd7fa8141032a0b6f7212` | Captured from QuickCuts' own UI under `AGPL-3.0-only` using the built-in synthetic demo clip (`public/demo/demo-short.mp4`) and synthetic caption preview. Shows the 9:16 TheaterPlayer with visible captions and the ShortQueue sidebar. No personal media, paths, or credentials are shown. | UI screenshot only; regenerate if the interface changes. |
| `docs/screenshots/engines.png` | 309406 | `57d26be21839c2e58935a597be21768962b07052030d2df5d37d8ff2b04a3279` | Captured from QuickCuts' own UI under `AGPL-3.0-only` using an isolated temporary profile. Shows the Engines drawer with the transparent optional-component cards for the CPU runtime, FFmpeg, Whisper, and YuNet opt-in, including download sizes and upstream licenses. No personal paths, media, or credentials are shown. | UI screenshot only; regenerate if the interface changes. |

The frontend build also emits Inter WOFF2 subsets from the locked
`@fontsource-variable/inter` npm package; those are build outputs from the
locked dependency, not separate hand-authored assets.

## Font generation reproducibility

`backend/clipforge_backend/assets/InterVariable.ttf` is generated from the
locked `@fontsource-variable/inter` WOFF2 file using `fontTools` (a
development/build-only dependency, not installed in production). The
generation sets `TTFont.flavor = None` and restores the recorded
`head.modified` timestamp so the output matches the bundled SHA-256. Caption
rendering tests verify the bundled Inter and DejaVu fonts, and
`backend/pyproject.toml` package-data includes `assets/*.ttf` so installed
packages retain caption fonts outside the repository.

## Frontend icons and libraries

- React / React DOM / Scheduler: MIT, notices in `licenses/React.txt` and
  `licenses/Scheduler.txt`.
- Lucide React (including Feather-derived icons): ISC and MIT, notice in
  `licenses/Lucide.txt`.
- `@fontsource-variable/inter`: OFL-1.1, notice in `licenses/Inter.txt`.
- Demo clip and application icon provenance is recorded above; both remain
  flagged for owner confirmation before public distribution.

## Verification commands

```bash
sha256sum public/demo/demo-short.mp4 public/quickcuts-icon.svg \
  backend/clipforge_backend/assets/InterVariable.ttf \
  backend/clipforge_backend/assets/DejaVuSansMono.ttf
ffprobe -v error -show_entries format=duration,size:stream=codec_name,width,height \
  -of default=nw=1 public/demo/demo-short.mp4
```

## Optional engines and models

FFmpeg/FFprobe, faster-whisper/CTranslate2/PyAV/onnxruntime/Silero, OpenCV/
YuNet/Haar, ROCm PyTorch/OpenAI Whisper, and Whisper model weights are not
bundled. Their separate download terms and origins are disclosed in
`licenses/OPTIONAL_ENGINES.md`; review them before enabling or distributing
those downloads.
