let csrf = ''
export function setCsrf(value) { csrf = value || '' }
export async function api(path, options = {}) {
  const {form, body, headers, ...request} = options
  const response = await fetch('/api' + path, {
    credentials: 'same-origin', ...request,
    headers: {...(form ? {} : {'Content-Type': 'application/json'}), 'X-CSRF-Token': csrf, ...headers},
    body: form ?? (body === undefined ? undefined : JSON.stringify(body)),
  })
  const result = await response.json().catch(() => ({error: 'Сервер повернув некоректну відповідь.'}))
  if (!response.ok) {
    const error = new Error(result.error || 'Не вдалося виконати дію.')
    error.status = response.status
    if (response.status === 401 && path !== '/auth/login') window.dispatchEvent(new Event('session-expired'))
    throw error
  }
  return result
}
export function query(values) { return '?' + new URLSearchParams(Object.entries(values).filter(([, v]) => v !== '' && v != null)) }
export async function allProducts(warehouse_id) {
  let items = [], page = 1, result
  do { result = await api('/products' + query({page, warehouse_id, per_page: 100})); items.push(...result.items); page++ } while(result.items.length && items.length < result.total)
  return items
}
