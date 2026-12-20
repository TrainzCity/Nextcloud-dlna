// No network or credentials. UI logic runs against fake DOM, WebDAV and OCS.
const assert = require('node:assert/strict')
const fs = require('node:fs')
const vm = require('node:vm')
const path = require('node:path')
const endpoint='/nc/ocs/v2.php/apps/files_sharing/api/v1/shares', dav='/nc/remote.php/dav/files/alice'
class Element {
    constructor() { this.children=[]; this.dataset={} }
    append(...items) { this.children.push(...items) }
    replaceChildren() { this.children=[] }
    addEventListener(_,func) { this.click=func }
    querySelectorAll() { return [] }
}
const nodes = Object.fromEntries(['','-path','-state','-add','-refresh','-list'].map(k=>['nc-dlna'+k,new Element()]))
const node = k => nodes['nc-dlna'+k]
node('').dataset={owner:'alice',reader:'dlna',endpoint,dav}
const document={getElementById:id=>nodes[id],createElement:()=>new Element(),head:{dataset:{requesttoken:'test'}}}
const other={id:'1',uid_owner:'alice',share_type:0,share_with:'bob',path:'/secret.mp4',item_type:'file'}
const rows=[other]
let changes=[],allow=false,fail=false,issue,question
class DOMParser {
    parseFromString(text) {
        return {getElementsByTagNameNS:(_,name)=> name==='owner-id' ? [{textContent:'alice'}]
            : [{getElementsByTagNameNS:()=>text==='folder'?[{}]:[]}]}
    }
}
async function fetch(uri,{method,headers,body,credentials}) {
    try {
        assert.equal(credentials,'same-origin')
        assert.equal(headers.requesttoken,'test')
        if (fail) return {ok:false}
        if (method==='PROPFIND') {
            assert.equal(headers.Depth,'0')
            assert.ok(uri.startsWith(dav+'/'))
            return {ok:true,text:async()=>uri.endsWith('.mp4')?'file':'folder'}
        }
        assert.equal(headers['OCS-APIRequest'],'true')
        assert.ok(uri.startsWith(endpoint))
        if (method==='POST') {
            const p=Object.fromEntries(body)
            assert.equal(p.permissions,'1')
            assert.equal(p.shareType,'0')
            assert.equal(p.shareWith,'dlna')
            changes.push(p.path)
            rows.push({...other,share_with:'dlna',id:String(rows.length+1),file_source:rows.length+10,
                       permissions:1,path:p.path,item_type:p.path.endsWith('.mp4')?'file':'folder'})
        } else if (method==='DELETE') {
            assert.equal(uri,endpoint+'/2?format=json')
            rows.splice(1,1)
            changes.push('deleted')
        } else assert.equal(method,'GET')
        return {ok:true,json:async()=>({ocs:{meta:{status:'ok'},data:structuredClone(rows)}})}
    } catch(e) { issue=e;throw e }
}
vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../dlna_bridge/js/personal.js'),'utf8'),
    {document,window:{confirm:q=>{question=q;return allow}},location:{origin:'https://example.org'},
     URL,URLSearchParams,DOMParser,fetch})
async function add(p) { node('-path').value=p; await node('-add').click(); assert.ifError(issue) }
;(async()=>{
    await new Promise(resolve=>setImmediate(resolve))
    assert.equal(node('-list').children.length,0)
    await add('/Кино')
    assert.deepEqual(changes,[])
    allow=true
    for (const p of ['/','//','/../','/.private','a/../b']) await add(p)
    assert.deepEqual(changes,[])
    await add('/Архив/Клип 1.mp4')
    assert.ok(question.includes('только этот файл'))
    await add('/Семья/Поход')
    assert.ok(question.includes('будущим содержимым'))
    await add('/Семья/Поход/Вечер.mp4')
    assert.equal(node('-list').children.length,2)
    await node('-list').children[0].children[1].click()
    assert.equal(node('-list').children.length,1)
    assert.equal(rows[0].share_with,'bob')
    assert.equal(rows[1].path,'/Семья/Поход')
    fail=true
    await add('/Не удалось.mp4')
    assert.deepEqual(changes,['/Архив/Клип 1.mp4','/Семья/Поход','deleted'])
    assert.ok(node('-state').textContent.includes('Проверьте'))
    assert.ifError(issue)
    console.log('OK: root blocked, cancel, file, folder, inherited access, selective revoke, unrelated share, API error')
})().catch(e=>{console.error(e);process.exitCode=1})
