"""Independent regressions for defects discovered in the 1.0.0 archive."""
import threading
import time
from types import SimpleNamespace
from copy import deepcopy
import pytest
from black_arena.adapters import AdapterError
from black_arena.adapters.openai_compat import OpenAICompatAdapter, LlamaCppAdapter
from black_arena.server.scheduler import InferenceScheduler, SchedulerFull
from black_arena.server.conductor import MatchRunner
from black_arena.server.integrity import competition_fingerprint, endpoint_config_hash
from black_arena.server.career import model_careers, champions
from black_arena.server.seasons import career_filtered_by_season
from black_arena.server.sse import SSEHub
from black_arena.server.tournament import standings, _run_tournament_match

@pytest.mark.parametrize('response', [ {'choices': {'message': {}}}, {'choices':[{'message':{'content':'ok'}}], 'usage':{'total_tokens':'invalid'}} ])
def test_malformed_response_classified(response):
    with pytest.raises(AdapterError):
        OpenAICompatAdapter()._parse_response(response)

def test_generation_protocol_and_streaming():
    adapter=LlamaCppAdapter()
    payload=adapter._build_payload('m', [], {'n_predict':20})
    assert payload['max_tokens']==20 and 'n_predict' not in payload
    with pytest.raises(AdapterError):
        adapter._build_payload('m', [], {'stream':True})
    runner=MatchRunner.__new__(MatchRunner)
    assert runner._generation_limit_params({'endpoint_kind':'llamacpp','params':{}},10)=={'max_tokens':10}
    assert runner._generation_limit_params({'endpoint_kind':'llamacpp','params':{'native_completion':True}},10)=={'n_predict':10}
    assert runner._estimate_prompt_tokens([{'content':'123456789'}], {'endpoint_kind':'llamacpp'})>0

def test_scheduler_limit_changes():
    s=InferenceScheduler({'max_concurrent_per_endpoint':2})
    ticket=s.acquire('x', timeout_s=0)
    s.configure({'max_concurrent_per_endpoint':1})
    with pytest.raises(SchedulerFull):
        s.acquire('x', timeout_s=0)
    s.release(ticket)
    s.release(ticket)  # idempotent ownership release
    s.release(s.acquire('x',timeout_s=0))

def test_cancel_does_not_release_running_inference_slot():
    runner=MatchRunner.__new__(MatchRunner)
    runner.scheduler=InferenceScheduler({'max_concurrent_per_endpoint':1})
    runner.state=None
    runner._stop=threading.Event(); runner._terminate=threading.Event()
    runner._workers_lock=threading.Lock(); runner._workers=[]; runner.request_timeout=10
    runner._worker_prefix=f"inference-{id(runner):x}-"
    entered=threading.Event(); finish=threading.Event(); result=[]
    def complete(*a,**k):
        entered.set(); finish.wait(5); return {'text':'done'}
    t=threading.Thread(target=lambda:result.append(runner._invoke_model('a',{},SimpleNamespace(complete=complete),{'endpoint_id':'x'},[],1)))
    t.start()
    try:
        assert entered.wait(2)
        runner._stop.set(); t.join(2)
        assert not t.is_alive() and result[0][0]=='cancelled'
        with pytest.raises(SchedulerFull):
            runner.scheduler.acquire('x', timeout_s=0)
    finally:
        finish.set(); t.join(5)
    runner.scheduler.release(runner.scheduler.acquire('x',timeout_s=3))

def test_fingerprint_binds_inference_parameters():
    cfg={'roster':{'purple':{'agents':[{'id':'a','params':{'temperature':0.2}}]}}}
    other=deepcopy(cfg); other['roster']['purple']['agents'][0]['params']['temperature']=0.9
    assert competition_fingerprint(cfg)!=competition_fingerprint(other)
    ep={'kind':'llamacpp','params':{'temperature':0.2},'base_url':'http://localhost:1','api_key':'secret'}
    assert endpoint_config_hash(ep)!=endpoint_config_hash({**ep,'params':{'temperature':0.9}})
    assert endpoint_config_hash(ep)==endpoint_config_hash({**ep,'api_key':'changed'})

def match(mid, season='', fixture=False, both=False):
    return {'id':mid,'season_id':season,'status':'completed','winner':'purple',
            'config':{'execution_mode':'fixture' if fixture else 'live'},
            'roster':{'purple':{'agents':[{'model':'m'}]},'orange':{'agents':[{'model':'m' if both else 'n'}]}}}

def test_selfplay_and_season_statistics():
    rows=[match('a','s',both=True),match('b','other'),match('c','s',fixture=True)]
    db=SimpleNamespace(list_matches=lambda:rows,get_season=lambda s:{'id':s},get_endpoint=lambda i:None,get_events=lambda _:[])
    m=next(r for r in model_careers(db) if r['model']=='m')
    assert (m['matches'],m['self_play'],m['wins'],m['losses'])==(2,1,1,0)
    assert career_filtered_by_season(db,'s')[0]['self_play']==1
    assert career_filtered_by_season(db,'s')[0]['matches']==1

def test_fixture_championship_excluded():
    db=SimpleNamespace(list_tournaments=lambda:[{'id':'t','name':'championship','status':'done','config':{'format':'elimination'}}],list_tournament_rounds=lambda _: [{'round_no':1,'seq':0,'status':'done','match_id':'x','result':{'status':'completed','winner_side':'r'}}],get_match=lambda _:match('x',fixture=True))
    assert champions(db)==[]

def test_replay_window_filters_queued_duplicate():
    h=SSEHub(); sub=h.subscribe('m')
    for i in range(1,4): h.broadcast({'match_id':'m','seq':i})
    sub.advance(2)
    gen=sub.stream()
    try:
        assert b'connected' in next(gen)
        assert b'"seq": 3' in next(gen)
    finally: gen.close()

def test_completed_tournament_round_reuses_link():
    db=SimpleNamespace(update_tournament_round=lambda *args:None,get_match=lambda _:match('existing'),get_scores=lambda _:[])
    out=_run_tournament_match(SimpleNamespace(db=db),{'id':'t'},{'id':'r','match_id':'existing'},'a','b')
    assert out['match_id']=='existing' and out['winner']=='purple'

def test_standings_resolve_bracket_sides_and_scores():
    rounds=[{'round_no':1,'seq':0,'side_a':'a','side_b':'','status':'bye','result':{'winner_side':'a'}},{'round_no':2,'seq':0,'side_a':'winner:1:0','side_b':'b','status':'done','result':{'status':'completed','winner_side':'b','totals':{'purple':2,'orange':3}}}]
    table={r['roster']:r for r in standings(SimpleNamespace(db=SimpleNamespace(list_tournament_rounds=lambda _:rounds)), 't')}
    assert set(table)=={'a','b'} and table['a']['byes']==1
    assert table['b']['wins']==1 and table['b']['points']==3

def test_model_limit_added_with_request_already_running():
    scheduler=InferenceScheduler({'max_concurrent_per_endpoint':2})
    ticket=scheduler.acquire('e','m',timeout_s=0)
    scheduler.configure({'per_model_concurrency':{'m':1}})
    with pytest.raises(SchedulerFull):
        scheduler.acquire('e','m',timeout_s=0)
    scheduler.release(ticket)
    scheduler.release(scheduler.acquire('e','m',timeout_s=0))


def test_http_timeout_classification():
    import socket
    import urllib.error
    from unittest.mock import patch
    from black_arena.adapters.base import http_json
    for error in (socket.timeout("timed out"), TimeoutError("timed out"),
                  urllib.error.URLError(socket.timeout("timed out"))):
        with patch("urllib.request.urlopen", side_effect=error):
            with pytest.raises(AdapterError) as exc:
                http_json("http://localhost:1")
            assert exc.value.kind == "timeout"
    with patch("urllib.request.urlopen", side_effect=urllib.error.URLError(ConnectionRefusedError("refused"))):
        with pytest.raises(AdapterError) as exc:
            http_json("http://localhost:1")
        assert exc.value.kind == "connection"
