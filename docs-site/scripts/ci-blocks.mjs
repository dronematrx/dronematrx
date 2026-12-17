/**
 * Prints the commands of a documentation page as one bash script, so CI runs what the reader is told to type.
 *   ```bash ci              runs in order, in one shell
 *   ```bash ci=background   runs in the background; the script then waits for the server
 * Usage: node docs-site/scripts/ci-blocks.mjs docs-site/docs/developer/getting-started.md | bash
 */
import fs from 'node:fs'

const text = fs.readFileSync(process.argv[2], 'utf8').replaceAll('\r\n', '\n')
const blocks = [...text.matchAll(/^```bash ci(=background)?\n([\s\S]*?)^```$/gm)]
if (!blocks.length) throw new Error(`no "bash ci" blocks in ${process.argv[2]}`)
console.log('set -eo pipefail\nset -x')
for (const [, background, code] of blocks) {
  if (background) console.log(`${code.trim()} > /tmp/server.log 2>&1 &\nfor i in $(seq 60); do curl -sf http://localhost:8000/health > /dev/null && break; sleep 1; done`)
  else console.log(code.trim())
}
