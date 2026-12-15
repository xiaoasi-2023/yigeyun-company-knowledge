import {build} from 'vite'
import {writeFileSync} from 'node:fs'
// Use Vite's supported API so a completed build is distinct from CLI shutdown.
const result = await build({configFile:'vite.project.config.mjs', build:{outDir:'dist-atlas-next'}})
if (!result || (Array.isArray(result) && !result.length)) throw new Error('Vite produced no build result')
writeFileSync('dist-atlas-next/build-complete.json', JSON.stringify({completed:true,at:new Date().toISOString(),node:process.version}) + '\n', 'utf8')
console.log('Project build promise resolved')
