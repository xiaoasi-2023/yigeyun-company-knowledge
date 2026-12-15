// Keep the extension's visual rules inside its native route; never restyle
// WeKnora login, sidebar, document library, Wiki or original conversations.
import {createRequire} from 'node:module'
import {readFileSync, writeFileSync} from 'node:fs'
import path from 'node:path'
const require = createRequire(path.join(process.cwd(), 'package.json'))
const postcss = require('postcss')
const source = path.join(process.cwd(), 'src/project-studio')
const css = postcss.parse(readFileSync(path.join(source, 'studio.css'), 'utf8'))
css.walkRules(rule => {
  if (rule.parent.type === 'atrule' && /keyframes$/i.test(rule.parent.name)) return
  rule.selectors = rule.selectors.map(selector => {
    if (selector === ':root' || selector === 'body' || selector === 'html') return '.project-workspace'
    return '.project-workspace ' + selector
  })
})
css.append(`
.project-workspace .studio-shell{height:100%;min-height:0;width:100%;padding-bottom:0;overflow:hidden}
.project-workspace .studio-main{min-height:0;overflow:hidden;width:100%}
.project-workspace .studio-topbar{height:54px;flex-shrink:0}
.project-workspace .boot-screen,.project-workspace .login-screen{min-height:100%;height:100%}
.project-workspace .modal-backdrop{position:absolute;inset:0}
.project-workspace .network-toolbar{flex-wrap:wrap}
@media(max-width:820px){.project-workspace .studio-shell{height:auto;min-height:100%;overflow:visible}.project-workspace .studio-main{overflow:visible}}
`)
writeFileSync(path.join(source, 'project-scoped.css'), css.toString(), 'utf8')
