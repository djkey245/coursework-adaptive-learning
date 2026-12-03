import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '@/api/client'
import { api } from '@/api/endpoints'
import { useProject } from '@/stores/project'
import BookReader from './BookReader.vue'

const render = vi.fn(async () => {})
const destroy = vi.fn()
vi.mock('@/lib/pdf', () => ({
  openPdf: vi.fn(async (data: ArrayBuffer) => ({
    count: new Uint8Array(data)[0],
    render,
    destroy,
  })),
}))

/** «PDF», у першому байті якого — кількість сторінок (так його читає мок `openPdf`). */
function pdfOf(pages: number): ArrayBuffer {
  return new Uint8Array([pages]).buffer
}

beforeEach(() => {
  setActivePinia(createPinia())
  vi.restoreAllMocks()
  render.mockClear()
  destroy.mockClear()
  useProject().projectId = 'p1'
})

describe('BookReader', () => {
  it('показує сторінки оригінального PDF і дочитує далі', async () => {
    const pdf = vi
      .spyOn(api.book, 'pagesPdf')
      .mockResolvedValueOnce(pdfOf(4))
      .mockResolvedValueOnce(pdfOf(3))
    const w = mount(BookReader, { props: { ranges: [[75, 78]] } })
    await flushPromises()

    expect(pdf).toHaveBeenCalledWith('p1', 75, 78)
    const pages = w.findAll('[data-test=reader-page]')
    expect(pages.map((p) => p.find('figcaption').text())).toEqual([
      'с. 75',
      'с. 76',
      'с. 77',
      'с. 78',
    ])
    expect(w.findAll('canvas')).toHaveLength(4)
    expect(render).toHaveBeenCalledTimes(4)

    await w.get('[data-test=reader-more]').trigger('click')
    await flushPromises()
    expect(pdf).toHaveBeenLastCalledWith('p1', 79, 81)
    expect(w.findAll('[data-test=reader-page]')).toHaveLength(7)

    w.unmount()
    expect(destroy).toHaveBeenCalledTimes(2)
  })

  it('EPUB читається текстом сторінок; кілька діапазонів — перемикач', async () => {
    vi.spyOn(api.book, 'pagesPdf').mockRejectedValue(
      new ApiError(409, 'not_pdf', 'Книга не у форматі PDF.'),
    )
    const text = vi.spyOn(api.book, 'pages').mockImplementation(async (_id, start, end) => ({
      format: 'epub',
      page_count: 50,
      start,
      end,
      pages: Array.from({ length: end - start + 1 }, (_, i) => ({
        page_no: start + i,
        text: `Розділ ${start + i}`,
      })),
    }))
    const w = mount(BookReader, {
      props: {
        ranges: [
          [3, 4],
          [10, 10],
        ],
        focusPage: 10,
      },
    })
    await flushPromises()

    // Сторінка з вердикту квізу — відкривається її діапазон.
    expect(text).toHaveBeenCalledWith('p1', 10, 10)
    expect(w.get('[data-test=reader-page]').text()).toContain('Розділ 10')
    expect(w.find('canvas').exists()).toBe(false)

    await w.findAll('[data-test=reader-range]')[0].trigger('click')
    await flushPromises()
    expect(text).toHaveBeenLastCalledWith('p1', 3, 4)
    expect(w.findAll('[data-test=reader-page]').map((p) => p.find('.br-text').text())).toEqual([
      'Розділ 3',
      'Розділ 4',
    ])
  })

  it('кінець книги й помилки', async () => {
    vi.spyOn(api.book, 'pagesPdf')
      .mockResolvedValueOnce(pdfOf(1))
      .mockRejectedValueOnce(new ApiError(422, 'bad_range', 'поза книгою'))
    const w = mount(BookReader, { props: { ranges: [[9, 9]] } })
    await flushPromises()
    await w.get('[data-test=reader-more]').trigger('click')
    await flushPromises()
    expect(w.text()).toContain('Це кінець книги')
    expect(w.find('[data-test=reader-more]').exists()).toBe(false)

    vi.spyOn(api.book, 'pagesPdf').mockRejectedValue(new ApiError(503, 'x', 'Сервіс недоступний'))
    const broken = mount(BookReader, { props: { ranges: [[1, 2]] } })
    await flushPromises()
    expect(broken.get('[data-test=reader-error]').text()).toContain('Сервіс недоступний')
  })

  it('відповідь старого діапазону не потрапляє на екран, а її PDF закривається', async () => {
    let first!: (v: ArrayBuffer) => void
    vi.spyOn(api.book, 'pagesPdf')
      .mockImplementationOnce(() => new Promise((res) => (first = res)))
      .mockResolvedValueOnce(pdfOf(1))
    const w = mount(BookReader, {
      props: {
        ranges: [
          [3, 4],
          [10, 10],
        ],
      },
    })
    await w.findAll('[data-test=reader-range]')[1].trigger('click')
    await flushPromises()
    first(pdfOf(2))
    await flushPromises()
    expect(w.findAll('[data-test=reader-page]').map((p) => p.find('figcaption').text())).toEqual([
      'с. 10',
    ])
    expect(destroy).toHaveBeenCalledTimes(1)
  })

  it('закриття посеред малювання не дає помилки; збій PDF.js → текст сторінок', async () => {
    vi.spyOn(api.book, 'pagesPdf').mockResolvedValue(pdfOf(2))
    render.mockImplementationOnce(() => Promise.reject(new Error('Worker was destroyed')))
    const w = mount(BookReader, { props: { ranges: [[1, 2]] } })
    w.unmount()
    await flushPromises()
    expect(destroy).toHaveBeenCalled()

    const { openPdf } = await import('@/lib/pdf')
    vi.mocked(openPdf).mockRejectedValueOnce(new Error('Invalid PDF structure'))
    vi.spyOn(api.book, 'pages').mockResolvedValue({
      format: 'pdf',
      page_count: 9,
      start: 1,
      end: 1,
      pages: [{ page_no: 1, text: 'Текст сторінки' }],
    })
    const t = mount(BookReader, { props: { ranges: [[1, 1]] } })
    await flushPromises()
    expect(t.get('[data-test=reader-page]').text()).toContain('Текст сторінки')
    expect(t.find('[data-test=reader-error]').exists()).toBe(false)
  })
})
