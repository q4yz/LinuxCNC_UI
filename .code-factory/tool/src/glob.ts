/**
 * Portable glob matcher using forward-slash normalized relative paths.
 * Supports **, *, and ? wildcards consistently across OSes.
 */
export function normalizePath(inputPath: string): string {
  if (!inputPath) {
    return '';
  }
  let normalized = inputPath.replace(/\\/g, '/');
  while (normalized.startsWith('./')) {
    normalized = normalized.slice(2);
  }
  while (normalized.startsWith('/')) {
    normalized = normalized.slice(1);
  }
  return normalized;
}

export function compileGlob(glob: string): RegExp {
  const normGlob = normalizePath(glob);
  let regexStr = '^';
  let i = 0;

  while (i < normGlob.length) {
    const ch = normGlob[i];
    if (ch === '*') {
      if (i + 1 < normGlob.length && normGlob[i + 1] === '*') {
        if (i + 2 < normGlob.length && normGlob[i + 2] === '/') {
          regexStr += '(?:.*/)?';
          i += 3;
        } else {
          regexStr += '.*';
          i += 2;
        }
      } else {
        regexStr += '[^/]*';
        i += 1;
      }
    } else if (ch === '?') {
      regexStr += '[^/]';
      i += 1;
    } else if ('\\.^$|()[]{}+'.includes(ch)) {
      regexStr += `\\${ch}`;
      i += 1;
    } else {
      regexStr += ch;
      i += 1;
    }
  }

  regexStr += '$';
  return new RegExp(regexStr);
}

export function matchesGlob(glob: string, filePath: string): boolean {
  const normPath = normalizePath(filePath);
  return compileGlob(glob).test(normPath);
}

export function matchesAnyGlob(globs: string[], filePath: string): boolean {
  if (!globs.length) {
    return false;
  }
  const normPath = normalizePath(filePath);
  return globs.some((glob) => compileGlob(glob).test(normPath));
}
