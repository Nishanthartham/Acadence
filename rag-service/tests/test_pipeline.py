import io
from dataclasses import replace
from unittest.mock import Mock
import pytest
from fastapi import HTTPException
from app.documents import chunks, parse
from app import models
from app.main import route
from app.auth import authorize


def test_chunking_preserves_pages_and_overlap():
    text = ' '.join(f'word{i}' for i in range(1000))
    rows = chunks([(1,text),(2,'Next slide')],size=500,overlap=100)
    assert rows[-1] == {'page':2,'content':'Next slide'}
    assert all(len(r['content']) <= 500 for r in rows)
    assert rows[0]['content'][-100:] == rows[1]['content'][:100]
    assert text.endswith(rows[-2]['content'])


def test_pdf_and_pptx_extraction():
    import pymupdf
    from pptx import Presentation
    doc=pymupdf.open();page=doc.new_page();page.insert_text((72,72),'B+ tree insertion splits a full leaf.')
    assert 'splits' in parse(doc.tobytes(),'lecture.pdf')[0][1]
    doc.close()
    deck=Presentation();slide=deck.slides.add_slide(deck.slide_layouts[1]);slide.shapes.title.text='Normalization'
    buffer=io.BytesIO();deck.save(buffer)
    assert 'Normalization' in parse(buffer.getvalue(),'lecture.pptx')[0][1]


def test_rejects_invalid_and_scanned_files():
    import pymupdf
    with pytest.raises(HTTPException) as exc: parse(b'nope','x.exe')
    assert exc.value.status_code == 415
    with pytest.raises(HTTPException): parse(b'broken','x.pdf')
    doc=pymupdf.open();doc.new_page()
    with pytest.raises(HTTPException) as exc: parse(doc.tobytes(),'scan.pdf')
    assert exc.value.status_code == 422
    doc.close()


def test_local_embedding_ranks_relevant_passage(monkeypatch):
    monkeypatch.setattr(models,'settings',replace(models.settings,provider='local'))
    query,relevant,irrelevant=models.embed(['B tree insertion','B tree insertion splits leaf nodes','renaissance painting colors'])
    dot=lambda a,b:sum(x*y for x,y in zip(a,b))
    assert dot(query,relevant)>dot(query,irrelevant)
    assert len(query)==384
    assert models.generate('missing',[],[]) == 'I do not have enough accessible course evidence to answer this question.'

@pytest.mark.parametrize('question,expected',[
    ('When is Homework 3 due?','structured'),('What are my grades?','structured'),
    ('When is Homework 3?','structured'),('What should I study based on my grades?','mixed'),('Explain normalization','semantic'),
    ('What should I review based on my grades and score?','mixed')])
def test_routing(question,expected): assert route(question)==expected


def test_membership_fails_closed():
    conn=Mock();conn.execute.return_value.fetchone.return_value=None
    with pytest.raises(HTTPException) as exc: authorize(conn,2,99)
    assert exc.value.status_code==403
    args=conn.execute.call_args.args
    assert args[1]==(2,99)
    assert "account_status='ACTIVE'" in args[0]


def test_generation_rejects_invented_citation(monkeypatch):
    monkeypatch.setattr(models,'settings',replace(models.settings,provider='openai'))
    monkeypatch.setattr(models,'provider',lambda *a:{'choices':[{'message':{'content':'Unsupported [99]'}}]})
    assert 'could not be grounded' in models.generate('test',[{'content':'A fact'}],[])
