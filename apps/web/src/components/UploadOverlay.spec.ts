import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '@/api/client'
import { api } from '@/api/endpoints'
import type { Project } from '@/api/types'
import UploadOverlay from './UploadOverlay.vue'

vi.mock('@/realtime/echo', () => ({ subscribeProject: () => () => {} }))

const MB = 1024 * 1024

function project(id: string): Project {
  return {
    id,
    title: 'Книга',
    created_at: null,
    updated_at: null,
    plan: { goal: null, has_roadmap: false },
    book: {
      run_id: 'r1',
      profile: 'default',
      p_humanities: null,
      estimate: null,
      status: 'pending',
      progress: {},
    },
  }
}

function file(name: string, type: string, size = 1000): File {
  const f = new File(['x'], name, { type })
  Object.defineProperty(f, 'size', { value: size })
  return f
}

async function pick(wrapper: ReturnType<typeof mount>, f: File) {
  const input = wrapper.find('input[type=file]')
  Object.defineProperty(input.element, 'files', { value: [f], configurable: true })
  await input.trigger('change')
  await flushPromises()
}

beforeEach(() => setActivePinia(createPinia()))

describe('UploadOverlay', () => {
  it('відхиляє .txt без запиту', async () => {
    const create = vi.spyOn(api.projects, 'create')
    const wrapper = mount(UploadOverlay)
    await pick(wrapper, file('a.txt', 'text/plain'))
    expect(create).not.toHaveBeenCalled()
    expect(wrapper.find('[role=alert]').text()).toContain('PDF або EPUB')
  })

  it.each([
    ['book.epub', 'application/octet-stream'],
    ['BOOK.EPUB', ''],
    ['scan.PDF', 'application/octet-stream'],
  ])('приймає %s з MIME «%s» за розширенням', async (name, type) => {
    const create = vi.spyOn(api.projects, 'create').mockResolvedValue(project('p1'))
    const wrapper = mount(UploadOverlay)
    await pick(wrapper, file(name, type))
    expect(create).toHaveBeenCalledTimes(1)
    expect(wrapper.find('[role=alert]').exists()).toBe(false)
  })

  it('відхиляє файл понад 200 МБ без запиту', async () => {
    const create = vi.spyOn(api.projects, 'create')
    const wrapper = mount(UploadOverlay)
    await pick(wrapper, file('big.pdf', 'application/pdf', 200 * MB + 1))
    expect(create).not.toHaveBeenCalled()
    expect(wrapper.find('[role=alert]').text()).toContain('200 МБ')
  })

  it('показує message з 422 scan_not_supported', async () => {
    vi.spyOn(api.projects, 'create').mockRejectedValue(
      new ApiError(
        422,
        'scan_not_supported',
        'Це скан без тексту, такі книги поки не підтримуються',
      ),
    )
    const wrapper = mount(UploadOverlay)
    await pick(wrapper, file('a.pdf', 'application/pdf'))
    expect(wrapper.find('[role=alert]').text()).toContain('Це скан без тексту')
  })

  it('надсилає profile auto за замовчуванням і емітить created', async () => {
    const created = project('p1')
    const create = vi.spyOn(api.projects, 'create').mockResolvedValue(created)
    const wrapper = mount(UploadOverlay)
    await pick(wrapper, file('a.epub', 'application/epub+zip'))
    expect(create).toHaveBeenCalledWith(expect.any(File), { profile: 'auto' }, expect.any(Function))
    expect(wrapper.emitted('created')?.[0]).toEqual([created])
  })

  it('передає profile з пропса', async () => {
    const create = vi.spyOn(api.projects, 'create').mockResolvedValue(project('p1'))
    const wrapper = mount(UploadOverlay, { props: { profile: 'humanities' } })
    await pick(wrapper, file('a.pdf', 'application/pdf'))
    expect(create).toHaveBeenCalledWith(
      expect.any(File),
      { profile: 'humanities' },
      expect.any(Function),
    )
  })
})
