import {
  createRouter,
  createWebHistory,
  type RouteLocationNormalizedGeneric,
  type RouteRecordRaw,
} from 'vue-router'
import { safeNext } from './lib/safeNext'
import { useAuth } from './stores/auth'
import LibraryView from './views/LibraryView.vue'
import LoginView from './views/LoginView.vue'
import MapTab from './views/tabs/MapTab.vue'
import PathTab from './views/tabs/PathTab.vue'
import ReportTab from './views/tabs/ReportTab.vue'
import SkillsTab from './views/tabs/SkillsTab.vue'
import ProjectView from './views/ProjectView.vue'

export const routes: RouteRecordRaw[] = [
  { path: '/login', name: 'login', component: LoginView },
  { path: '/', name: 'library', component: LibraryView },
  {
    path: '/projects/:id',
    component: ProjectView,
    children: [
      {
        path: '',
        redirect: (to) => ({
          path: `/projects/${String(to.params.id)}/path`,
          query: to.query,
        }),
      },
      { path: 'path', name: 'project-path', component: PathTab, meta: { tab: 'path' } },
      { path: 'skills', name: 'project-skills', component: SkillsTab, meta: { tab: 'skills' } },
      { path: 'map', name: 'project-map', component: MapTab, meta: { tab: 'map' } },
      { path: 'report', name: 'project-report', component: ReportTab, meta: { tab: 'report' } },
    ],
  },
  { path: '/:pathMatch(.*)*', redirect: '/' },
]

export function createAppRouter(history = createWebHistory()) {
  const router = createRouter({ history, routes })

  router.beforeEach(async (to: RouteLocationNormalizedGeneric) => {
    const auth = useAuth()
    if (!auth.ready) await auth.init()

    if (to.name === 'login') return auth.user ? safeNext(to.query.next) : true
    if (!auth.user) return { name: 'login', query: { next: to.fullPath } }
    return true
  })

  return router
}
