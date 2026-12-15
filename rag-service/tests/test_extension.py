from contextlib import contextmanager
from dataclasses import replace
from unittest.mock import Mock
from fastapi.testclient import TestClient
from app import auth, main


def test_canvas_instance_requires_auth_and_reports_only_origin(monkeypatch):
    client = TestClient(main.app)
    assert client.get('/rag/canvas/instance').status_code == 401
    main.app.dependency_overrides[auth.identity] = lambda: 1
    try:
        monkeypatch.setattr(main, 'settings', replace(main.settings, canvas_url='https://canvas.umn.edu'))
        assert client.get('/rag/canvas/instance').json() == {'origin':'https://canvas.umn.edu'}
        monkeypatch.setattr(main, 'settings', replace(main.settings, canvas_url=''))
        assert client.get('/rag/canvas/instance').json() == {'origin':None}
    finally:
        main.app.dependency_overrides.clear()


def test_explicit_canvas_context_excludes_other_canvas_courses(monkeypatch):
    records = [dict(resource_id='local',canvas_course_id=None),
               dict(resource_id='current',canvas_course_id=10),
               dict(resource_id='other',canvas_course_id=20)]
    conn = Mock()
    conn.execute.return_value.fetchall.return_value = records
    @contextmanager
    def connection(): yield conn
    monkeypatch.setattr(main,'connection',connection)
    monkeypatch.setattr(auth,'authorize',lambda *a:None)
    conn.execute.return_value.fetchone.return_value = None
    monkeypatch.setattr(main.workspace,'cached_records',lambda *a:{'assignments':[],'grades':[],'last_synced_at':None})
    canvas = Mock(); canvas.visible.return_value = True
    monkeypatch.setattr(main,'Canvas',lambda token:canvas)
    retrieval = Mock(return_value=[]);monkeypatch.setattr(main,'retrieve',retrieval)
    monkeypatch.setattr(main,'generate',lambda *a:'answer')
    main.query(1,main.Query(question='Explain trees',canvas_token='test',canvas_course_id=10),1)
    assert retrieval.call_args.args[-1] == ['local','current']
    canvas.visible.assert_called_once_with(records[1])


def test_canvas_page_sync_builds_canonical_link_without_html_url(monkeypatch):
    from app import canvas as module
    from contextlib import contextmanager
    monkeypatch.setattr(module,'settings',replace(module.settings,canvas_url='https://canvas.umn.edu'))
    fake=Mock()
    fake.items.side_effect=[[{'url':'lecture-1','published':True}],[]]
    fake.get.return_value.json.return_value={'title':'Lecture','body':'Trees','published':True,'locked_for_user':False,'updated_at':'v1'}
    monkeypatch.setattr(module,'Canvas',lambda token:fake)
    ingest=Mock(return_value={'resource_id':'r'});monkeypatch.setattr(module,'ingest',ingest)
    @contextmanager
    def connection(): yield Mock()
    monkeypatch.setattr(module,'connection',connection)
    result=module._sync(1,1,10,'test')
    assert result['ingested']==1
    assert ingest.call_args.args[6]=='https://canvas.umn.edu/courses/10/pages/lecture-1'
