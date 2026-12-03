import { describe, expect, it } from 'vitest'
import type { Graph, Stage } from '@/api/types'
import { stageTitles } from './stages'

function graph(): Graph {
  return {
    tree: [
      { id: 'c1', level: 1, page_start: 1, page_end: 50, parent_id: null, title: 'Функції' },
      {
        id: 'p1',
        level: 2,
        page_start: 1,
        page_end: 20,
        parent_id: 'c1',
        title: 'Область визначення',
      },
      { id: 'p2', level: 2, page_start: 21, page_end: 40, parent_id: 'c1', title: '' },
      { id: 'p3', level: 3, page_start: 41, page_end: 50, parent_id: 'p2', title: '  ' },
    ],
    spheres: [
      {
        id: 's1',
        name: 'Адаптація параметра',
        description: '',
        book_order: 1,
        doc_node_id: 'p1',
        unit_count: 1,
      },
      {
        id: 's2',
        name: 'Витягування властивості',
        description: '',
        book_order: 2,
        doc_node_id: 'p3',
        unit_count: 1,
      },
      {
        id: 's3',
        name: 'Реорганізація коду',
        description: '',
        book_order: 3,
        doc_node_id: null,
        unit_count: 1,
      },
    ],
    units: [],
    edges: [],
    associations: [],
  }
}

const st = (index: number, sphere_ids: string[], title?: string): Stage => ({
  index,
  sphere_ids,
  minutes: 10,
  title,
})

describe('stageTitles', () => {
  it('зберігає змістовний title', () => {
    expect(stageTitles([st(0, ['s1'], 'Вступ до границь')], graph())).toEqual(['Вступ до границь'])
  })

  it('порожній title → назва параграфа першої сфери', () => {
    expect(stageTitles([st(0, ['s1'])], graph())).toEqual(['Область визначення'])
    expect(stageTitles([st(0, ['s1'], '  ')], graph())).toEqual(['Область визначення'])
  })

  it('«РОЗДІЛ 1» → назва параграфа', () => {
    expect(stageTitles([st(0, ['s1'], 'РОЗДІЛ 1')], graph())).toEqual(['Область визначення'])
    expect(stageTitles([st(0, ['s1'], 'Розділ 12.')], graph())).toEqual(['Область визначення'])
  })

  it('порожній вузол → найглибший непорожній предок', () => {
    expect(stageTitles([st(0, ['s2'])], graph())).toEqual(['Функції'])
  })

  it('без вузла дерева → бере назву теми всередині або «Етап N»', () => {
    expect(stageTitles([st(0, ['s3']), st(1, [])], graph())).toEqual([
      'Реорганізація коду',
      'Етап 2',
    ])
  })

  it('прибирає «Глава N», «Unit N», «Приложение» та не чіпає змістовні слова типу «Модуль числа»', () => {
    expect(
      stageTitles(
        [
          st(0, ['s1'], 'Глава 2 Работа с ответной реакцией'),
          st(1, ['s2'], 'Unit 3: Loops and conditions'),
          st(2, ['s3'], 'Приложение Реорганизация кода'),
          st(3, ['s1'], 'Модуль числа'),
          st(4, ['s2'], 'Глава 25'),
        ],
        graph(),
      ),
    ).toEqual([
      'Работа с ответной реакцией',
      'Loops and conditions',
      'Реорганизация кода',
      'Модуль числа',
      'Функції',
    ])
  })

  it('розбиті сусіди з різними темами беруть назви тем усередині без «частина N»', () => {
    const titles = stageTitles(
      [
        st(0, ['s1'], 'Глава 25 Способы разрыва зависимостей · частина 1'),
        st(1, ['s2', 's3'], 'Глава 25 Способы разрыва зависимостей · частина 2'),
      ],
      graph(),
    )
    expect(titles).toEqual(['Адаптація параметра', 'Витягування властивості, Реорганізація коду'])
  })

  it('однакові сусіди з однаковими темами отримують «частина N» як запасний варіант', () => {
    const titles = stageTitles(
      [st(0, ['s1']), st(1, ['s1']), st(2, ['s2']), st(3, ['s1'])],
      graph(),
    )
    expect(titles).toEqual([
      'Область визначення, частина 1',
      'Область визначення, частина 2',
      'Функції',
      'Область визначення',
    ])
  })
})
