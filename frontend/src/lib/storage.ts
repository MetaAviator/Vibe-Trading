// Safe localStorage access. Storage APIs THROW (SecurityError/QuotaExceededError)
// in restricted contexts — blocked third-party iframes, WebViews with DOM storage
// off, zero-quota private modes. Only the index.html boot script guards itself;
// every in-app access must go through these wrappers so a locked-down browser
// degrades to in-memory defaults instead of white-screening the app.

export function safeGet(key: string): string | null {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

export function safeSet(key: string, value: string): boolean {
  try {
    localStorage.setItem(key, value);
    return true;
  } catch {
    return false;
  }
}

export function safeRemove(key: string): boolean {
  try {
    localStorage.removeItem(key);
    return true;
  } catch {
    return false;
  }
}

export function safeStorageKeys(prefix: string): string[] | null {
  try {
    const keys: string[] = [];
    for (let index = 0; index < localStorage.length; index++) {
      const key = localStorage.key(index);
      if (key?.startsWith(prefix)) keys.push(key);
    }
    return keys;
  } catch {
    return null;
  }
}
