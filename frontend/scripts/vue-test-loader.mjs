// Minimal loader hook.

// @intent:INT-0086 Node tests load the frontend's TypeScript source directly with strip-types
export async function resolve(specifier, context, nextResolve) {
  const isRelative = specifier.startsWith('./') || specifier.startsWith('../');
  const hasExt = /\.[a-z0-9]+$/i.test(specifier);

  if (!isRelative) {
    // Absolute URLs and bare specifiers are handled by Node + the
    // strip-types loader directly; don't rewrite.
    return nextResolve(specifier, context);
  }

  if (hasExt) {
    // Relative + .ts: strip the extension so the resolver + strip
    // -types loader can complete the job.
    if (specifier.endsWith('.ts')) {
      return nextResolve(specifier.slice(0, -3), context);
    }
    return nextResolve(specifier, context);
  }

  // Relative + extensionless: try the default resolver first
  // (covers .js / .mjs / .cjs / package.json), then fall back to .ts.
  // Node's ESM resolver does not expand directory imports to an
  // ``index`` barrel (unlike bundlers), so also try
  // ``<specifier>/index.ts`` — src barrels like
  // ``entities/temperature`` rely on this under the test runner.
  try {
    return await nextResolve(specifier, context);
  } catch (err) {
    if (err && (err.code === 'ERR_MODULE_NOT_FOUND' || err.code === 'ERR_UNSUPPORTED_DIR_IMPORT')) {
      try {
        return await nextResolve(specifier + '.ts', context);
      } catch {
        return nextResolve(specifier + '/index.ts', context);
      }
    }
    throw err;
  }
}
