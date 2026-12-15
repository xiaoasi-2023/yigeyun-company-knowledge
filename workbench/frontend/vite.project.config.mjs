import {mergeConfig} from 'vite'
import upstream from './vite.config.ts'
// Bound preprocessing memory for the larger native platform build.
export default mergeConfig(upstream, {css: {preprocessorMaxWorkers: 0}})
