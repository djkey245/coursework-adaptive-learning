/**
 * Рендер сторінок PDF у canvas через PDF.js (`pdfjs-dist`). Модуль і воркер вантажаться
 * ліниво, лише коли учень відкриває читалку, — основний бандл не росте.
 */

export interface PdfPages {
  count: number
  /** Малює сторінку `index` (з 0) у canvas з різкістю під ширину `width` (CSS-пікселі). */
  render(index: number, canvas: HTMLCanvasElement, width: number): Promise<void>
  destroy(): void
}

export async function openPdf(data: ArrayBuffer): Promise<PdfPages> {
  const [pdfjs, worker] = await Promise.all([
    import('pdfjs-dist'),
    import('pdfjs-dist/build/pdf.worker.min.mjs?url'),
  ])
  pdfjs.GlobalWorkerOptions.workerSrc = worker.default
  const task = pdfjs.getDocument({ data })
  const doc = await task.promise
  return {
    count: doc.numPages,
    async render(index, canvas, width) {
      const page = await doc.getPage(index + 1)
      const base = page.getViewport({ scale: 1 })
      const ratio = window.devicePixelRatio || 1
      const viewport = page.getViewport({ scale: (width / base.width) * ratio })
      canvas.width = Math.floor(viewport.width)
      canvas.height = Math.floor(viewport.height)
      canvas.style.width = '100%'
      canvas.style.aspectRatio = `${base.width} / ${base.height}`
      await page.render({ canvas, viewport }).promise
    },
    destroy() {
      void task.destroy()
    },
  }
}
