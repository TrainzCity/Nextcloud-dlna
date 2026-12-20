(() => {
    'use strict'
    function init() {
        const panel = document.getElementById('nc-dlna')
        if (!panel || panel.dataset.ready) return
        panel.dataset.ready = 'true'
        const { owner, reader, fileid, endpoint } = panel.dataset
        const state = document.getElementById('nc-dlna-state')
        const toggle = document.getElementById('nc-dlna-toggle')
        const path = '/DLNA'
        let current

        async function api(method, suffix, params) {
            const url = new URL(endpoint + suffix, location.origin)
            if (url.origin !== location.origin) throw Error()
            url.searchParams.set('format', 'json')
            const headers = { 'OCS-APIRequest': 'true', Accept: 'application/json' }
            const token = document.head.dataset.requesttoken
            if (token) headers.requesttoken = token
            if (method === 'GET') url.searchParams.set('path', path)
            const r = await fetch(url, { method, headers, body: params,
                credentials: 'same-origin', redirect: 'error', cache: 'no-store' })
            if (!r.ok) throw Error()
            const { ocs } = await r.json()
            if (ocs?.meta?.status !== 'ok') throw Error()
            return ocs.data
        }

        async function find() {
            const items = await api('GET', '')
            if (!Array.isArray(items)) throw Error()
            const shares = items.filter(s => s.uid_owner === owner && s.share_with === reader
                && Number(s.share_type) === 0 && s.path === path)
            if (!shares.length) return null
            const s = shares[0]
            if (shares.length !== 1 || s.item_type !== 'folder' || String(s.file_source) !== fileid
                || !/^[0-9]+$/.test(s.id)) throw Error()
            return s
        }

        function display(s) {
            current = s
            state.textContent = !s ? 'Доступ не предоставлен' : Number(s.permissions) === 1
                ? 'Предоставлен доступ на чтение'
                : 'Права отличаются от режима чтения. Проверьте их в разделе «Файлы».'
            toggle.textContent = s ? 'Отозвать доступ' : 'Открыть для DLNA'
            toggle.classList.toggle('primary', !s)
        }

        async function update(change) {
            toggle.disabled = true
            try {
                const share = await find()
                if (change && current !== undefined && String(share?.id) === String(current?.id)) {
                    const question = share
                        ? 'Отозвать общий доступ ' + reader + ' к папке /DLNA? Это остановит раздачу.'
                        : 'Разрешить ' + reader + ' читать всю папку /DLNA? Домашние устройства смогут копировать медиа.'
                    if (window.confirm(question)) {
                        if (share) {
                            await api('DELETE', '/' + share.id)
                        } else {
                            await api('POST', '', new URLSearchParams({
                                path, shareType: '0', shareWith: reader, permissions: '1', sendMail: 'false'
                            }))
                        }
                        display(await find())
                        return
                    }
                }
                display(share)
            } catch {
                current = undefined
                state.textContent = 'Проверьте папку и права общего доступа в «Файлах», затем обновите страницу.'
                toggle.textContent = 'Проверить'
                toggle.classList.remove('primary')
            } finally {
                toggle.disabled = false
            }
        }
        toggle.addEventListener('click', () => update(true))
        update(false)
    }
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init)
    else init()
})()
