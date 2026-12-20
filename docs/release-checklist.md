# Release readiness checklist

This checklist covers manual gates that CI cannot prove. CI runs without
secrets or publishing permissions and does not publish artifacts.

## Automated gates (CI)

- Isolated CPU backend tests (`uv sync --frozen`, `pytest`) and frontend tests
  plus production build (`npm ci`, `npm test -- --run`, `npm run build`).
- Packaging and licensing tests under `scripts/tests/`.
- Source tree scan for host-specific paths and high-confidence credentials
  (`scripts/package_source.py --scan-tree .`).
- Production package build with a standalone uv-managed Python 3.12, package
  scan for banned engines/models/native links, source archive scan, SPDX 2.3
  structural validation, and a rebuild from the extracted source archive with
  no `.git` directory.

## Manual release gates

1. **Review the exact diff and package contents.** Confirm no user media,
   caches, local configuration, credentials, or host-specific paths are
   included. Confirm the source archive matches the distributed build.
2. **History review before public disclosure.** A working-tree scan does not
   remove secrets or personal paths from Git history. Review history (for
   example with a dedicated secret scanner and a path/identifier search) and
   decide whether any remediation is needed. Do not rewrite history without
   separate approval and coordination.
3. **Provenance and rights.** Review `docs/provenance.md`, resolve flagged
   uncertainties for the demo clip, icon, and fonts, and confirm notices and
   source obligations for the exact binary package (including nested native
   components inside CPython, Pillow, NumPy, and pydantic-core). Preserve the matching
   source archive with every binary release. This is not legal clearance.
4. **Private security reporting.** Enable GitHub **Private vulnerability reporting**
    under **Settings → Security → Code security and analysis** before
   a public release, and verify the **Security → Report a vulnerability** flow
   works. Until then, follow the pre-enablement instructions in
   `SECURITY.md`; do not publish a fabricated email address.
5. **Remote access review.** Re-check `SECURITY.md` token guidance and test
   remote mode only on an isolated profile/network. Confirm tokens are not
   logged or committed and can be rotated.
6. **Optional hardware checks (not available on standard CPU CI).** On a host
   with AMD GPUs, exercise real VAAPI encode, real ROCm Whisper transcription
   on each GPU, the native desktop folder picker, and the desktop-entry
   installer. Record results and hardware details without including personal
   paths or usernames.
7. **Optional engines and models.** Verify separate downloads remain opt-in,
   hash-verified where applicable, and are not bundled in the production
   package. Confirm the FFmpeg download is labeled as a third-party
   FFmpeg-Builds provider download, and that YuNet/cached models are verified
   against pinned SHA-256 values. Confirm YuNet is explicit opt-in install only
   with SHA-256 verification and zero automatic first-use or job-time downloads
   (OpenCV Haar cascade is the offline default). Review their separate terms
   before enabling them.
8. **Publishing is manual.** Tagging, creating a GitHub release, uploading
   assets, and enabling any publishing workflow require explicit maintainer
   action and appropriate credentials outside this CI workflow.
