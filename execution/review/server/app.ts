import { readFile, realpath, stat } from 'node:fs/promises';
import path from 'node:path';
import { SkillDeleteError } from '../../cua/skills/host-delete.js';
import Fastify, { type FastifyError, type FastifyInstance } from 'fastify';
import type { RuntimeLayout } from '../../cua/contracts/types.js';
import { ReviewConflictError, ReviewReadonlyError } from '../service/task-save.js';
import type { ReviewServerIdentity } from '../shared/types.js';
import { registerReviewRoutes, type ReviewRouteDependencies } from './routes.js';

export const reviewBodyLimit = 2 * 1024 * 1024;

function errorStatus(error: unknown): number {
  if (error instanceof ReviewConflictError) return 409;
  if (error instanceof ReviewReadonlyError) return 403;
  const statusCode = Number((error as FastifyError | undefined)?.statusCode);
  return Number.isInteger(statusCode) && statusCode >= 400 && statusCode <= 599 ? statusCode : 400;
}

const staticTypes: Record<string, string> = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.webp': 'image/webp',
  '.gif': 'image/gif',
  '.ico': 'image/x-icon',
  '.woff': 'font/woff',
  '.woff2': 'font/woff2',
  '.ttf': 'font/ttf',
};

async function readStaticFile(root: string, name: string): Promise<Buffer | undefined> {
  try {
    const file = await realpath(path.join(root, name));
    const relative = path.relative(root, file);
    if (!relative || relative === '..' || relative.startsWith(`..${path.sep}`) || path.isAbsolute(relative)) {
      return undefined;
    }
    if (!(await stat(file)).isFile()) return undefined;
    return await readFile(file);
  } catch (error) {
    const code = (error as NodeJS.ErrnoException).code;
    if (code === 'ENOENT' || code === 'ENOTDIR') return undefined;
    throw error;
  }
}

export async function createReviewApp(options: {
  layout: RuntimeLayout;
  staticRoot: string;
  identity: ReviewServerIdentity;
  recordingsRoot?: string;
  executionRoot?: string;
  dependencies?: ReviewRouteDependencies;
}): Promise<FastifyInstance> {
  const app = Fastify({
    ajv: { customOptions: { removeAdditional: false } },
    bodyLimit: reviewBodyLimit,
    logger: false,
  });

  app.setErrorHandler((error, _request, reply) => {
    let message = String(error);
    if (error instanceof Error) message = error.message;
    if (error instanceof SkillDeleteError) message = error.userMessage;
    reply.code(errorStatus(error)).send({ error: message });
  });

  app.get('/api/review/identity', async () => options.identity);

  await app.register(registerReviewRoutes, {
    layout: options.layout,
    recordingsRoot: options.recordingsRoot,
    executionRoot: options.executionRoot,
    devMode: options.identity.devMode,
    dependencies: options.dependencies,
  });

  // API 可独立于前端构建启动，首次请求页面时再解析静态目录。
  let staticRoot: string | undefined;
  app.setNotFoundHandler(async (request, reply) => {
    let pathname: string;
    try {
      pathname = decodeURIComponent(request.url.split('?', 1)[0]);
    } catch {
      return reply.code(400).send({ error: '无效路径' });
    }
    if (pathname === '/api' || pathname.startsWith('/api/')) {
      return reply.code(404).send({ error: '接口不存在' });
    }
    if (request.method !== 'GET' && request.method !== 'HEAD') {
      return reply.code(404).send({ error: '页面不存在' });
    }
    if (!pathname.startsWith('/') || pathname.includes('//') || /[\\:\0]/u.test(pathname) ||
        pathname.split('/').some(part => part.startsWith('.'))) {
      return reply.code(404).send({ error: '页面不存在' });
    }

    // Vite 资源缺失时返回 404，带版本号的 SPA 路由仍可回退到首页。
    const type = staticTypes[path.extname(pathname).toLowerCase()];
    if (!type && (pathname.startsWith('/assets/') || pathname.endsWith('.map'))) {
      return reply.code(404).send({ error: '资源不存在' });
    }
    const name = type ? pathname.slice(1) : 'index.html';
    try {
      staticRoot ??= await realpath(options.staticRoot);
      const file = await readStaticFile(staticRoot, name);
      if (!file) return reply.code(404).send({ error: '资源不存在' });
      return reply.code(200)
        .header('Cache-Control', 'no-cache')
        .header('X-Content-Type-Options', 'nosniff')
        .type(type ?? staticTypes['.html'])
        .send(file);
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code === 'ENOENT') {
        return reply.code(404).send({ error: '页面不存在' });
      }
      return reply.code(500).send({ error: '静态资源读取失败' });
    }
  });

  await app.ready();
  return app;
}
