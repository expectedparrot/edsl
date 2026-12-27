// Cross-check Rust observations and every evaluation action with the existing JS rules.
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const {execFileSync} = require('node:child_process')
const folder = process.env.GRUNTZ || require('node:os').homedir() + '/teaching/gruntz'
const G = require(folder + '/game.js')
const V = require(folder + '/value.js')
const E = require(folder + '/elite.js')
const A = require(folder + '/arena.js')
const M = require(folder + '/simulate.js')
const {command} = require(folder + '/llm-referee.js')
const [project,model,dir,suite='test'] = process.argv.slice(2)
const binary = path.resolve(project,'target/release/examples/train')
const machine = JSON.parse(fs.readFileSync(path.join(project,'machine.json')))
const colors = ['green','blue']
const color = side => colors[side]
function state(s,revision) {
    const p = structuredClone(machine.fields.position.initial)
    for (const key of Object.keys(p.board)) {
        const u = s.board[G.at(key)]
        p.board[key] = u ? [color(u.side), u.kind, u.gear].filter(Boolean).join(' ') : ''
    }
    for (const key of Object.keys(p.reserve)) {
        const [side,kind] = key.split(' ')
        p.reserve[key] = s.reserve[colors.indexOf(side)][kind]
    }
    for (const c of colors) p.stars[c] = s.stars[colors.indexOf(c)]
    for (const key of ['setup','turn','moved','deployed','reason']) p[key]=s[key]
    p.side = color(s.side)
    p.first = color(s.first)
    p.winner = s.winner===null ? '' : color(s.winner)
    return {position:p,revision}
}
function rust(mode,items) {
    const input = items.map(item=>JSON.stringify(item)).join('\n')+'\n'
    const data = execFileSync(binary,[mode,model],{input,encoding:'utf8',maxBuffer:64*1024*1024})
    const rows = data.trim().split('\n').map(JSON.parse)
    assert.equal(rows.length,items.length)
    return rows
}

let seed=30219
const cases=[]
for(let k=0;k<32;k++){
    let s=G.initial(k%2)
    for(let i=0;i<100 && s.winner===null;i++){
        cases.push({s,i})
        const legal=G.legal(s)
        seed=(Math.imul(seed,1664525)+1013904223)>>>0
        s=G.play(s,legal[Math.floor(seed*legal.length/2**32)])
    }
}
const states=cases.map(({s,i})=>state(s,i))
const obs=rust('inspect',states)
let choices=0
for (const [i,row] of obs.entries()) {
    const s=cases[i].s
    assert.deepEqual(row.keys,V.keys)
    for (const project of [true,false]) {
        const x=V.features(s,project)
        const y=project?row.project:row.x
        assert(x.every((v,j)=>v===y[j]),'Feature mismatch at position '+i+' '+JSON.stringify([Array.from(x),y]))
    }
    assert.deepEqual(row.legal.sort(),G.legal(s).map(command).sort())
    choices+=row.legal.length
}
const selected=rust('play',states.slice(0,100))
function step(s,order){
    const action=G.legal(s).find(a=>command(a)===order)
    assert(action,'Illegal action '+order)
    return G.play(s,action)
}
for(const [i,row] of selected.entries()){
    assert.deepEqual(row.state,state(step(cases[i].s,row.order),cases[i].i+1))
}
console.log(JSON.stringify({positions:obs.length,choices,featureVectors:obs.length*2,play: selected.length}))

const jobs = A.jobs(suite)
const starts = jobs.map(j=>M.setup(j.attacker,j.defender,j.first))
fs.mkdirSync(dir,{recursive:true})
for(const [name,opponent] of Object.entries({random:undefined,zero:V.keys.map(()=>0),prior:V.start,elite:E.trained})) {
    const input=jobs.map(({side},i)=>({side:color(side),seed:19771+i,opponent,state:state(starts[i],6)}))
    const replies=rust('duel',input)
    const rows=replies.map((reply,i)=>{
        const job=jobs[i]
        const s=reply.orders.reduce(step,starts[i])
        assert.deepEqual(reply.final,state(s,6+reply.orders.length))
        assert(s.winner!==null || s.turn===61)
        return {...job,turns:Math.min(60,s.turn),orders:reply.orders,reason:s.reason,
            result:s.winner===null?'limit':s.winner===job.side?'win':'loss'}
    })
    const result={suite,opponent:name,totals:A.summary(rows),
        attack:A.summary(rows.filter(r=>r.first===r.side)),
        defense:A.summary(rows.filter(r=>r.first!==r.side))}
    fs.writeFileSync(path.join(dir,'native-'+name+'.json'),JSON.stringify({...result,rows},null,2))
    console.log(JSON.stringify(result))
}
