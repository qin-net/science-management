// Monaco's editor worker entry, bundled with the app so the editor never fetches a worker
// from a CDN. This module is only used from `new Worker(new URL(...))` in the client-only
// LaTeX editor component.
import "monaco-editor/editor/editor.worker.js";
