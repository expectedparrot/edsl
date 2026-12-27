// Compare evaluators with Gruntz's existing turn planner on fixed opening pairs.
const assert = require('node:assert/strict')
const fs = require('node:fs')
const {Worker, isMainThread, parentPort, workerData} = require('node:worker_threads')
const folder = process.env.GRUNTZ || require('node:os').homedir() + '/teaching/gruntz'
const G = require(folder + '/game.js')
const E = require(folder + '/elite.js')
const V = require(folder + '/value.js')
const M = require(folder + '/simulate.js')
const A = require(folder + '/arena.js')
const Coach = require(folder + '/coach.js')
const {command} = require(folder + '/llm-referee.js')

function game(job,w,opponent) {
    const {attacker,defender,first,side} = job
    let s = M.setup(attacker,defender,first), turns = 0
    const orders = []
    while (s.winner === null && turns < 60) {
        const turn = s.turn
        let plan
        if (s.side === side) plan = E.plan(s,w)
        else if (opponent === 'veteran') plan = Coach.plan(s,'veteran')
        else plan = E.plan(s,opponent === 'prior' ? V.start : E.trained)
        for (const a of plan) {
            assert.equal(s.turn,turn)
            const order = command(a)
            const choice = G.legal(s).find(b => command(b) === order)
            assert.deepEqual(a,choice)
            orders.push(order)
            s = G.play(s,choice)
        }
        assert(s.winner !== null || s.turn === turn + 1)
        turns++
    }
    return {...job,turns,orders,reason:s.reason,result:s.winner===null?'limit':s.winner===side?'win':'loss'}
}

if (!isMainThread) {
    const {w,opponent} = workerData
    parentPort.on('message',({i,job}) => parentPort.postMessage({i,row:game(job,w,opponent)}))
} else if (require.main === module) {
    const [file,dir,suite='test',opponent='prior'] = process.argv.slice(2)
    assert(['prior','elite','veteran'].includes(opponent))
    const model = JSON.parse(fs.readFileSync(file))
    const w = V.keys.map(k=>model.weights[k])
    assert(w.every(Number.isFinite))
    const jobs = suite === 'all' ? [] : A.jobs(suite)
    if (suite === 'all') {
        for (const attacker of Object.keys(M.formations))
            for (const defender of Object.keys(M.formations))
                for (const first of [0,1])
                    for (const side of [0,1])
                        jobs.push({attacker,defender,first,side})
    }
    const rows = new Array(jobs.length)
    assert(jobs.length)
    let index=0, done=0
    const start=Date.now()
    Promise.all(Array.from({length:8},()=>new Promise((resolve,reject)=>{
        const worker=new Worker(__filename,{workerData:{w,opponent}})
        function next(){
            if(index===jobs.length){worker.terminate();resolve();return}
            const i=index++
            worker.postMessage({i,job:jobs[i]})
        }
        worker.on('error',reject)
        worker.on('message',({i,row})=>{
            rows[i]=row
            if(++done%24===0)console.error(opponent,done,((Date.now()-start)/1000).toFixed(1)+'s')
            next()
        })
        next()
    }))).then(()=>{
        const result={suite,opponent,gamesTrained:model.games,totals:A.summary(rows),
            attack:A.summary(rows.filter(r=>r.first===r.side)),
            defense:A.summary(rows.filter(r=>r.first!==r.side))}
        fs.mkdirSync(dir,{recursive:true})
        const tag = suite==='test' ? '' : suite+'-'
        fs.writeFileSync(dir+'/search-'+tag+opponent+'.json',JSON.stringify({...result,rows},null,2))
        console.log(JSON.stringify(result))
    }).catch(e=>{console.error(e);process.exit(1)})
}
