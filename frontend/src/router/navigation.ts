import { BookOpen, Bot, GraduationCap, LayoutDashboard, Settings, UsersRound } from 'lucide-vue-next'

// 按侧栏显示顺序定义导航。编辑页和活动记录只关联相应菜单，不单独占一行。
export const directLinks = [
  { title: '工作台', path: '/dashboard', icon: LayoutDashboard },
  { title: 'HR Agent', path: '/agent', icon: Bot },
]

export const groups = [
  {
    title: '智能招聘',
    icon: UsersRound,
    links: [
      { title: 'JD 生成', path: '/recruitment/new' },
      { title: '岗位管理', path: '/recruitment' },
      { title: '简历筛选', path: '/recruitment/resumes' },
      { title: '面试方案', path: '/recruitment/interview-plans' },
      { title: '智能面试', path: '/recruitment/interviews' },
    ],
  },
  {
    title: '智能培训',
    icon: GraduationCap,
    links: [
      { title: '试卷生成', path: '/exams/new' },
      { title: '考试管理', path: '/exams' },
      { title: '成绩管理', path: '/exams/results' },
    ],
  },
  {
    title: '知识助理',
    icon: BookOpen,
    links: [
      { title: '制度问答', path: '/knowledge/ask' },
      { title: '知识库管理', path: '/knowledge' },
    ],
  },
  { title: '系统管理', icon: Settings, links: [{ title: '邮箱管理', path: '/mailboxes' }] },
]

export function navigationFor(path: string) {
  const entry = path.replace(/\/$/, '')
  let active = entry
  let detail = ''
  if (entry === '/activities') {
    active = '/dashboard'
    detail = '活动记录'
  } else if (entry === '/recruitment/jd') {
    active = '/recruitment/new'
  } else if (entry.startsWith('/recruitment/jd/')) {
    active = '/recruitment'
    detail = '岗位详情'
  } else if (entry.endsWith('/edit') && entry.startsWith('/exams/')) {
    active = '/exams'
    detail = '编辑试卷'
  }
  const group = groups.find((g) => g.links.some((link) => link.path === active))
  const link =
    group?.links.find((item) => item.path === active) ?? directLinks.find((item) => item.path === active)
  return {
    active,
    group: group?.title,
    parentPath: detail ? active : (group?.links[0]?.path ?? '/dashboard'),
    parent: detail && group ? link?.title : (group?.title ?? '工作台'),
    title: detail || (entry === '/dashboard' ? '运营概览' : link?.title),
  }
}
