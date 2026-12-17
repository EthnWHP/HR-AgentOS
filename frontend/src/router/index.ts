import { isShowcase } from '../platform'
import { createRouter, createWebHistory, createWebHashHistory } from 'vue-router'
import { useSession } from '../stores/session'
import AuthPage from '../views/AuthPage.vue'
import JobList from '../views/JobList.vue'

export const router = createRouter({
  history: isShowcase ? createWebHashHistory() : createWebHistory(),
  routes: [
    { path: '/login', component: AuthPage },
    { path: '/dashboard', component: () => import('../views/Dashboard.vue') },
    { path: '/activities', component: () => import('../views/Activities.vue') },
    { path: '/agent', component: () => import('../views/AgentWorkspace.vue') },
    {
      path: '/exam-share/:token',
      component: () => import('../views/ExamShare.vue'),
      meta: { examShare: true },
    },
    { path: '/exams', component: () => import('../views/ExamPapers.vue') },
    { path: '/exams/new', component: () => import('../views/ExamEditor.vue') },
    { path: '/exams/:id/edit', component: () => import('../views/ExamEditor.vue') },
    { path: '/exams/results', component: () => import('../views/ExamResults.vue') },
    { path: '/knowledge', component: () => import('../views/KnowledgeBase.vue') },
    { path: '/mailboxes', component: () => import('../views/Mailboxes.vue') },
    { path: '/knowledge/ask', component: () => import('../views/KnowledgeAssistant.vue') },
    { path: '/recruitment', component: JobList },
    {
      path: '/recruitment/resumes',
      component: () => import('../views/ResumeScreening.vue'),
    },
    {
      path: '/recruitment/interview-plans',
      component: () => import('../views/InterviewPlans.vue'),
    },
    {
      path: '/recruitment/interviews',
      component: () => import('../views/Interviews.vue'),
    },
    // 共用一条路由，首次保存替换地址时无需重建组件和丢弃草稿。
    {
      path: '/recruitment/jd/:id?',
      alias: '/recruitment/new',
      component: () => import('../views/JobEditor.vue'),
    },
    { path: '/:rest(.*)*', redirect: '/dashboard' },
  ],
  scrollBehavior: () => ({ top: 0 }),
})
router.beforeEach(async (to) => {
  if (to.meta.examShare) return
  const session = useSession()
  await session.restore()
  if (!session.username && to.path !== '/login') return '/login'
  if (session.username && to.path === '/login') return '/dashboard'
})
