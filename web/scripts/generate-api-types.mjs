import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const scriptDir = fileURLToPath(new URL('.', import.meta.url));
const webDir = path.resolve(scriptDir, '..');
const repoRoot = path.resolve(webDir, '..');
const outputPath = path.join(webDir, 'src', 'types', 'api.generated.ts');

const args = process.argv.slice(2);
const useLocal = args.includes('--local');
const urlFlagIndex = args.indexOf('--url');
const schemaUrl =
  (urlFlagIndex >= 0 ? args[urlFlagIndex + 1] : undefined) ??
  process.env.OPENAPI_SCHEMA_URL ??
  'http://127.0.0.1:8011/openapi.json';

function runOpenApiTypescript(inputTarget) {
  const cliEntry = path.join(webDir, 'node_modules', 'openapi-typescript', 'bin', 'cli.js');

  if (!fs.existsSync(cliEntry)) {
    throw new Error(`openapi-typescript CLI not found at ${cliEntry}. Run npm install first.`);
  }

  fs.mkdirSync(path.dirname(outputPath), { recursive: true });
  execFileSync(process.execPath, [cliEntry, inputTarget, '-o', outputPath], {
    cwd: webDir,
    stdio: 'inherit',
  });
}

function generateFromLocalFastApi() {
  const tempFile = path.join(os.tmpdir(), `fpl-openapi-${Date.now()}.json`);
  try {
    const pyScript = [
      'import json, sys',
      'from backend.main import app',
      'spec = app.openapi()',
      `with open(${JSON.stringify(tempFile)}, "w", encoding="utf-8") as f:`,
      '    json.dump(spec, f, indent=2)',
    ].join('\n');

    execFileSync('python', ['-c', pyScript], {
      cwd: repoRoot,
      stdio: 'inherit',
      env: {
        ...process.env,
        DATABASE_URL: 'sqlite:///:memory:',
        FPL_DEMO_MODE: 'true',
      },
    });

    runOpenApiTypescript(tempFile);
    console.log(`Generated ${path.relative(webDir, outputPath)} from local FastAPI OpenAPI schema.`);
  } finally {
    if (fs.existsSync(tempFile)) {
      fs.unlinkSync(tempFile);
    }
  }
}

try {
  if (useLocal) {
    generateFromLocalFastApi();
  } else {
    console.log(`Generating OpenAPI types from ${schemaUrl}...`);
    runOpenApiTypescript(schemaUrl);
    console.log(`Generated ${path.relative(webDir, outputPath)} from ${schemaUrl}.`);
  }
} catch (error) {
  console.error('\nFailed to generate OpenAPI TypeScript types.');
  if (!useLocal) {
    console.error('Tip: Start the isolated demo backend on port 8011, or run `npm run generate:api-types:local`.');
  }
  console.error(error instanceof Error ? error.message : String(error));
  process.exit(1);
}
