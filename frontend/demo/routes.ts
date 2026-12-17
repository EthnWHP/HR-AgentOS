// Previously shared links into the old guided preview still land on the matching page.
const oldLinks: Record<string, string> = {
  dashboard: '/dashboard',
  recruit: '/agent',
  interview: '/recruitment/interviews',
  knowledge: '/knowledge/ask',
  training: '/exams/new',
  mail: '/mailboxes',
}
const key = location.hash.slice(1).split('/')[0]
if (Object.hasOwn(oldLinks, key)) location.replace('#' + oldLinks[key])
