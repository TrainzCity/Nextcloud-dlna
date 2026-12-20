(() => {
    'use strict'
    function init() {
        const el = id => document.getElementById('nc-dlna' + id)
        const panel = el('')
        if (!panel || panel.dataset.ready) return
        panel.dataset.ready = 'true'
        const {owner, reader, endpoint, dav} = panel.dataset
        const state = el('-state'), list = el('-list'), input = el('-path')
        let busy = false
        class Notice extends Error {}

        async function send(url, method, body, headers) {
            if (new URL(url, location.origin).origin !== location.origin) throw Error()
            const token = document.head.dataset.requesttoken
            if (token) headers.requesttoken = token
            const r = await fetch(url, {method, body, headers, credentials:'same-origin',
                redirect:'error', cache:'no-store'})
            if (!r.ok) throw Error()
            return r
        }

        async function api(method, suffix='', params) {
            const r = await send(endpoint + suffix + '?format=json', method, params,
                {'OCS-APIRequest':'true', Accept:'application/json'})
            const {ocs} = await r.json()
            if (ocs?.meta?.status !== 'ok') throw Error()
            return ocs.data
        }

        async function grants() {
            const rows = await api('GET')
            return rows.filter(s => s.uid_owner === owner && s.share_with === reader
                && String(s.share_type) === '0' && typeof s.path === 'string'
                && ['file','folder'].includes(s.item_type) && /^\d+$/.test(String(s.id)))
        }

        async function publish() {
            const parts = input.value.trim().replace(/^\/|\/$/g,'').split('/')
            if (parts.some(p => !p || p.startsWith('.') || /[\\\x00-\x1f]|%[0-9a-f]{2}/i.test(p))) {
                throw new Notice('Укажите конкретную папку или файл. Корень и скрытые пути запрещены.')
            }
            const path = '/' + parts.join('/')
            const existing = await grants()
            if (existing.some(s => s.path === path || (s.item_type === 'folder' && path.startsWith(s.path+'/')))) {
                throw new Notice('На объект или родительскую папку уже выдан доступ.')
            }
            const r = await send(dav + '/' + parts.map(encodeURIComponent).join('/'), 'PROPFIND',
                '<d:propfind xmlns:d="DAV:" xmlns:oc="http://owncloud.org/ns"><d:prop>' +
                '<d:resourcetype/><oc:owner-id/></d:prop></d:propfind>',
                {'Depth':'0','Content-Type':'application/xml','X-Requested-With':'XMLHttpRequest'})
            const doc = new DOMParser().parseFromString(await r.text(),'application/xml')
            const types = doc.getElementsByTagNameNS('DAV:', 'resourcetype')
            const uid = doc.getElementsByTagNameNS('http://owncloud.org/ns','owner-id')[0]?.textContent
            if (types.length !== 1 || uid !== owner) throw new Notice('Проверьте путь и владельца объекта.')
            const folder = types[0].getElementsByTagNameNS('DAV:','collection').length > 0
            const what = folder ? 'папку со всем текущим и будущим содержимым' : 'только этот файл'
            if (!window.confirm('Разрешить ' + reader + ' читать ' + what + '?\n' + path +
                '\nУстройства в сети смогут копировать медиа без пароля.')) return
            await api('POST','',new URLSearchParams({path,shareType:'0',shareWith:reader,permissions:'1',sendMail:'false'}))
            input.value = ''
        }

        async function revoke(s) {
            if (!window.confirm('Отозвать доступ ' + reader + ' к ' + s.path +
                '?\nДругие разрешения, включая доступ через родительские папки, сохранятся.')) return
            const still = (await grants()).some(x => x.id === s.id && x.file_source === s.file_source && x.path === s.path)
            if (!still) throw new Notice('Разрешение изменилось. Обновите список.')
            await api('DELETE','/'+s.id)
        }

        function render(rows) {
            list.replaceChildren()
            for (const s of rows) {
                const row = document.createElement('div')
                row.className = 'nc-dlna-row'
                const info = document.createElement('div')
                const name = document.createElement('strong')
                name.textContent = s.path
                const description = document.createElement('p')
                description.textContent = Number(s.permissions) !== 1 ? 'Эти права не подходят для DLNA. Оставьте только чтение.'
                    : s.item_type === 'folder' ? 'Папка со всеми вложениями' : 'Отдельный файл'
                info.append(name,description)
                const btn = document.createElement('button')
                btn.type = 'button'
                btn.textContent = 'Отозвать доступ'
                btn.addEventListener('click',() => update(() => revoke(s)))
                row.append(info,btn)
                list.append(row)
            }
            state.textContent = rows.length ? 'Прямых разрешений — ' + rows.length : 'Нет общих папок и файлов.'
        }

        async function update(action) {
            if (busy) return
            busy = true
            panel.querySelectorAll('button').forEach(b => {b.disabled = true})
            try {
                if (action) await action()
                render(await grants())
            } catch (e) {
                state.textContent = e instanceof Notice ? e.message :
                    'Проверьте путь и общий доступ в «Файлах», затем обновите список.'
            } finally {
                busy = false
                panel.querySelectorAll('button').forEach(b => {b.disabled = false})
            }
        }
        el('-add').addEventListener('click',() => update(publish))
        el('-refresh').addEventListener('click',() => update())
        update()
    }
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init)
    else init()
})()
