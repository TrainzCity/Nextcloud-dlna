// No network. Simulates the DOM and authenticated Nextcloud OCS requests.
const assert = require('node:assert/strict')
const fs = require('node:fs')
const vm = require('node:vm')
const path = require('node:path')
const endpoint = '/cloud/ocs/v2.php/apps/files_sharing/api/v1/shares'
const origin = 'https://example.org'
const dataset = {owner:'alice', reader:'dlna', fileid:'219', endpoint}
const state = {}
let click, allow = false, fail = false, changes = []
const toggle = {
    classList:{toggle(){},remove(){}},
    addEventListener(name, callback) {assert.equal(name,'click'); click = callback}
}
const elements = {'nc-dlna':{dataset},'nc-dlna-state':state,'nc-dlna-toggle':toggle}
const document = {getElementById:id=>elements[id], head:{dataset:{requesttoken:'token'}}}
const other = {uid_owner:'alice',share_with:'bob',share_type:0,id:'19',item_type:'folder',path:'/DLNA',file_source:219,permissions:1}
const shares = [other]
let issue
async function fetch(url, {headers,method,body,credentials}) {
    try {
        assert.equal(credentials,'same-origin')
        assert.equal(headers['OCS-APIRequest'],'true')
        assert.equal(headers.requesttoken,'token')
        assert.equal(url.origin, origin)
        assert.equal(url.searchParams.get('format'),'json')
        if (fail) return {ok:false}
        if (method === 'GET') {
            assert.equal(url.pathname, endpoint)
            assert.equal(url.searchParams.get('path'), '/DLNA')
        } else if (method === 'POST') {
            assert.equal(url.pathname,endpoint)
            assert.deepEqual(Object.fromEntries(body),{shareWith:'dlna',shareType:'0',permissions:'1',path:'/DLNA',sendMail:'false'})
            shares.push({...other,id:'42',share_with:'dlna'})
            changes.push(method)
        } else {
            assert.equal(method,'DELETE')
            assert.equal(url.pathname,endpoint+'/42')
            shares.pop()
            changes.push(method)
        }
        return {ok:true,json:async()=>({ocs:{meta:{status:'ok'},data:structuredClone(shares)}})}
    } catch (e) { issue = e; throw e }
}
vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../dlna_bridge/js/personal.js'),'utf8'),
    {document,window:{confirm:()=>allow},location:{origin},URL,URLSearchParams,fetch})
;(async()=>{
    await new Promise(resolve=>setImmediate(resolve))
    assert.ifError(issue)
    assert.equal(toggle.textContent,'Открыть для DLNA')
    await click()
    assert.deepEqual(changes,[])
    allow = true
    await click()
    assert.ifError(issue)
    assert.equal(toggle.textContent,'Отозвать доступ')
    await click()
    assert.ifError(issue)
    assert.deepEqual(shares,[other])
    assert.equal(toggle.textContent,'Открыть для DLNA')
    fail = true
    await click()
    assert.equal(toggle.textContent,'Проверить')
    fail = false
    await click()
    assert.equal(toggle.textContent,'Открыть для DLNA')
    assert.deepEqual(changes,['POST','DELETE'])
    assert.ifError(issue)
    console.log('OK: cancel, grant, revoke, unrelated share, error and retry')
})().catch(e=>{console.error(e);process.exitCode=1})
