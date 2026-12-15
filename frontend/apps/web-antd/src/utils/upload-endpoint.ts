// Hash navigation uses / as its pathname. Preserve a real route over an
// unrelated fragment when the app is running in history mode.
export function browserUploadEndpoint(): 'admin' | 'tenant' | 'user' {
  const { hash, pathname } = window.location;
  const path = /^\/(?:admin|tenant|user)(?:\/|$)/.test(pathname)
    ? pathname
    : hash.slice(1);
  const area = path.split(/[/?#]/)[1];
  return area === 'admin' || area === 'tenant' ? area : 'user';
}
