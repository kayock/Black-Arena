import {test} from 'node:test';
import assert from 'node:assert/strict';
const streams=[];
class FakeEventSource {
  constructor(url) {this.url=url;this.handlers={};streams.push(this);}
  addEventListener(n, cb){this.handlers[n]=cb;}
  close(){this.closed=true;}
  send(match_id,seq){this.handlers.arena({data:JSON.stringify({match_id,seq})});}
}
globalThis.EventSource=FakeEventSource;
const {connectSSE,disconnectSSE,onArenaEvent}=await import('../frontend/js/api.js');
test('sequence numbers are scoped to each match and obsolete streams cannot emit',()=>{
  const got=[];const off=onArenaEvent(e=>got.push([e.match_id,e.seq]));
  try{
    connectSSE('a'); const a=streams.at(-1);a.send('a',1);a.send('a',1);
    connectSSE('b');const b=streams.at(-1);a.send('a',2);b.send('b',1);
    assert.equal(a.closed,true);assert.deepEqual(got,[['a',1],['b',1]]);
    connectSSE('a',5);const c=streams.at(-1);assert.match(c.url,/since=5/);
    c.send('a',5);c.send('a',6);assert.deepEqual(got.at(-1),['a',6]);assert.equal(got.length,3);
    disconnectSSE();c.send('a',7);assert.equal(got.length,3);
  }finally{off();disconnectSSE();}
});
