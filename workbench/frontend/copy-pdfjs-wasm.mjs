import {copyFileSync, existsSync, mkdirSync, readdirSync} from 'node:fs'
import {resolve, join} from 'node:path'

// On this Windows installation, Node fs.cpSync crashes before returning even
// when invoked directly. Copy the decoder tree with individual file operations.
export function copyPdfJsWasm(sourceDir, outputDir) {
  if (!existsSync(resolve(sourceDir, 'jbig2.wasm'))) throw new Error('Required PDF.js jbig2 decoder is missing')
  const copy = (source, target) => {
    mkdirSync(target, {recursive:true})
    for (const item of readdirSync(source, {withFileTypes:true})) {
      if (item.isSymbolicLink()) throw new Error('Unexpected PDF.js resource link')
      if (item.isDirectory()) copy(join(source,item.name), join(target,item.name))
      else if (item.isFile()) copyFileSync(join(source,item.name),join(target,item.name))
    }
  }
  copy(sourceDir,outputDir)
}
