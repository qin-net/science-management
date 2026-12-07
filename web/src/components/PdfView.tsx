"use client";

import { useEffect, useRef, useState } from "react";

import type { ReaderOutline } from "@/components/PdfOutline";
import { PdfHighlight, PdfSelection } from "@/components/PdfSelection";
import { api, ApiFailure } from "@/lib/api";
import type { Block, GlyphGeometry, PdfBox } from "@/lib/types";

type PdfDocument = import("pdfjs-dist").PDFDocumentProxy;
type LoadingTask = import("pdfjs-dist").PDFDocumentLoadingTask;
type RenderTask = import("pdfjs-dist").RenderTask;

const SCALE = 1.4;

type OcrBox = { text: string; confidence: number; box: PdfBox };
type OcrPage = {
  paper_id: string;
  version_id: string;
  page: number;
  page_count: number | null;
  boxes: OcrBox[];
};

async function openDocument(url: string): Promise<LoadingTask> {
  const pdfjs = await import("pdfjs-dist");
  pdfjs.GlobalWorkerOptions.workerSrc = new URL(
    "pdfjs-dist/build/pdf.worker.min.mjs",
    import.meta.url,
  ).toString();
  return pdfjs.getDocument({ url, withCredentials: true });
}

/**
 * Renders one page. The highlight is positioned in percentages of the rendered page: the
 * bbox is normalized to the displayed page, the same frame as a PDF.js viewport, so crop
 * boxes and /Rotate need no conversion here.
 */
export function PdfView({
  url,
  page,
  highlight,
  annotationBoxes,
  pendingBoxes,
  geometry,
  onSelectRange,
  onSelectionStart,
  onPageChange,
  onOutline,
  projectId,
  paperId,
  pageHasText = true,
}: {
  url: string;
  page: number;
  highlight: Block | null;
  annotationBoxes: { id: string; box: PdfBox }[];
  pendingBoxes: { id: string; box: PdfBox }[];
  geometry: GlyphGeometry[];
  projectId?: string;
  paperId?: string;
  /** False means the parser found no text on this page, so OCR is a reasonable fallback. */
  pageHasText?: boolean;
  onSelectRange: (blockId: string, start: number, end: number, endBlockId: string) => void;
  onSelectionStart: () => void;
  onPageChange: (page: number) => void;
  onOutline: (outline: ReaderOutline | null) => void;
}) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const [document, setDocument] = useState<PdfDocument | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const [renderedPage, setRenderedPage] = useState<number | null>(null);
  const [ocrOn, setOcrOn] = useState(false);
  const [ocr, setOcr] = useState<OcrPage | null>(null);
  const [ocrBusy, setOcrBusy] = useState(false);
  const [ocrError, setOcrError] = useState<ApiFailure | null>(null);

  useEffect(() => {
    if (!ocrOn || !projectId || !paperId) {
      return;
    }
    // Fetch only because the user asked (or the page changed while the toggle is on).
    let current = true;
    setOcrBusy(true);
    setOcrError(null);
    setOcr(null);
    api<OcrPage>(`/projects/${projectId}/papers/${paperId}/ocr?page=${page}`)
      .then((data) => {
        if (current && data.page === page) setOcr(data);
      })
      .catch((error: unknown) => {
        if (current) setOcrError(error as ApiFailure);
      })
      .finally(() => {
        if (current) setOcrBusy(false);
      });
    return () => {
      current = false;
    };
  }, [ocrOn, page, projectId, paperId]);

  useEffect(() => {
    let current = true;
    let loading: LoadingTask | null = null;
    setDocument(null);
    onOutline(null);
    setFailed(null);
    setRenderedPage(null);
    openDocument(url)
      .then(async (task) => {
        if (!current) {
          void task.destroy();
          return;
        }
        loading = task;
        const loaded = await task.promise;
        if (!current) return;
        setDocument(loaded);
        void loaded.getOutline().then(
          (items) => { if (current) onOutline({ url, document: loaded, items: items ?? [] }); },
          () => { if (current) onOutline({ url, document: loaded, items: [], failed: true }); },
        );
      })
      .catch((error: unknown) => {
        if (current) {
          setFailed(error instanceof Error ? error.name : "PDF 加载失败");
        }
      });
    return () => {
      current = false;
      void loading?.destroy();
    };
  }, [url, onOutline]);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!document || !canvas) {
      return;
    }
    let task: RenderTask | null = null;
    let current = true;
    setRenderedPage(null);
    void (async () => {
      const pdfPage = await document.getPage(page);
      if (!current) {
        return;
      }
      const viewport = pdfPage.getViewport({ scale: SCALE });
      canvas.width = Math.floor(viewport.width);
      canvas.height = Math.floor(viewport.height);
      task = pdfPage.render({ canvas, viewport });
      try {
        await task.promise;
        if (current) {
          setRenderedPage(page);
        }
      } catch (error) {
        // A newer page interrupts this render; only real failures are worth showing.
        if ((error as Error).name !== "RenderingCancelledException" && current) {
          setFailed((error as Error).name);
        }
      }
    })();
    return () => {
      current = false;
      task?.cancel();
    };
  }, [document, page]);

  if (failed) {
    return (
      <div className="notice error" data-testid="pdf-error">
        <strong>PDF 无法在阅读器中打开</strong>
        <span className="mono muted">{failed}</span>
      </div>
    );
  }

  const box = highlight?.page_no === page ? highlight.bbox : null;
  return (
    <>
      <div className="pdf-toolbar">
        <button disabled={page <= 1} onClick={() => onPageChange(page - 1)}>
          上一页
        </button>
        <span data-testid="page-indicator">
          第 {page} / {document?.numPages ?? "…"} 页
        </span>
        <button
          disabled={!document || page >= document.numPages}
          onClick={() => onPageChange(page + 1)}
        >
          下一页
        </button>
        {projectId && paperId && (
          <button
            type="button"
            data-testid="ocr-toggle"
            aria-pressed={ocrOn}
            disabled={ocrBusy}
            onClick={() => setOcrOn((value) => !value)}
          >
            {ocrBusy ? "正在识别…" : "OCR 文字框"}
          </button>
        )}
      </div>
      {projectId && paperId && !pageHasText && (
        <p className="muted small" data-testid="ocr-hint">
          这一页没有可提取的文字层；可以打开「OCR 文字框」尝试识别扫描文字。
        </p>
      )}
      {ocrError && (
        <p className="notice error" role="alert" data-testid="ocr-error">
          {ocrError.status === 503
            ? "本机没有安装 tesseract 或缺少所需语言数据，OCR 不可用。"
            : "OCR 识别失败，请稍后重试。"}
        </p>
      )}
      {!document && <p className="muted">正在加载 PDF…</p>}
      <div
        className="pdf-page"
        data-testid="pdf-page"
        data-rendered-page={renderedPage ?? undefined}
      >
        <canvas ref={canvasRef} />
        {renderedPage === page && (
          <>
            {annotationBoxes.map(({ id, box }) => (
              <PdfHighlight key={id} box={box} kind="annotation" />
            ))}
            {pendingBoxes.map(({ id, box }) => <PdfHighlight key={id} box={box} kind="preview" />)}
            {pendingBoxes.length === 0 && box && <PdfHighlight box={box} />}
            {ocrOn && ocr?.page === page && ocr.boxes.map((item, index) => (
              <div
                key={`${index}:${item.text}`}
                className="pdf-ocr-box"
                data-testid="ocr-box"
                data-confidence={item.confidence}
                title={`${item.text} · ${Math.round(item.confidence * 100)}%`}
                style={{
                  left: `${item.box[0] * 100}%`,
                  top: `${item.box[1] * 100}%`,
                  width: `${(item.box[2] - item.box[0]) * 100}%`,
                  height: `${(item.box[3] - item.box[1]) * 100}%`,
                }}
              >
                <span>{item.text}</span>
              </div>
            ))}
            {geometry.length > 0 && (
              <PdfSelection
                key={page}
                lines={geometry}
                onStart={onSelectionStart}
                onSelect={onSelectRange}
              />
            )}
          </>
        )}
      </div>
    </>
  );
}
