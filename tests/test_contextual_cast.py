from dataclasses import replace
from hashlib import sha256
from pathlib import Path
import sqlite3
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'backend'))
from contextual_cast import Person, Proposal, ReviewedTurn, Span, parse_proposals, plan_turns, propose
from cv_store import CastStore, Voice
from story_evidence import AccessDenied, Grant, InvalidEvidence, Scope, SourceChunk


class Fake:
    def __init__(self, results):
        self.results = results
        self.called = []

    def infer_cast(self, **kw):
        self.called.append(kw)
        return self.results


class ContextualTest(unittest.TestCase):
    def setUp(self):
        self.scope = Scope('owner', 'book', 'rev')
        self.text = 'アオとミドリがいた。案内役のアオは言った。「入って」\n「アオ、また来る」\nとミドリが答えた。\n「待って」と案内役が叫んだ。'
        self.chunk = SourceChunk(7, 100, self.text)
        self.grant = Grant(self.scope, 7, 100, sha256(self.text.encode()).hexdigest(),
                           100, 'taleforge:contextual-cast', True)
        self.roster = (Person('ao', 'アオ', ('案内役',)), Person('midori', 'ミドリ'))
        self.a, self.b, self.c = map(self.span, ('「入って」', '「アオ、また来る」', '「待って」'))
        self.p1 = Proposal('speaker', 'アオ', 'ao', self.span('案内役のアオは言った'), self.a)
        self.p2 = Proposal('speaker', 'ミドリ', 'midori', self.span('ミドリが答えた'), self.b)
        self.p3 = Proposal('speaker', '案内役', 'ao', self.span('と案内役が叫んだ'), self.c, 'tense')
        self.cast = CastStore(sqlite3.connect(':memory:'))
        self.addCleanup(self.cast.db.close)
        for i in ('ao', 'midori', 'narrator'):
            v = Voice(i, 'v1', 'irodori', 'ja', True)
            self.cast.assign(actor=self.scope, project=self.scope, slot=i, expected_version=0,
                             voice_id=i, catalog={i:v}, character_ids=frozenset({'ao','midori'}))

    def span(self, q):
        i = self.text.index(q)
        return Span(i, i+len(q), q)

    def propose(self, *p, grant=None, roster=None):
        f = Fake(list(p))
        batch = propose(actor=self.scope, grant=grant or self.grant, chunk=self.chunk,
                        roster=self.roster if roster is None else roster, clock=9, gateway=f)
        self.assertEqual(f.called, [dict(passage=self.text, roster=batch.roster, policy='local_only')])
        return batch

    def test_canonical_fixed_even_when_delivery_changes(self):
        batch = self.propose(self.p1, self.p2, self.p3)
        plan = plan_turns(actor=self.scope, cast=self.cast,
            turns=tuple(ReviewedTurn(self.chunk, batch, p.turn, p) for p in batch.proposals))
        self.assertEqual([r.person_id for r in plan], ['ao','midori','ao'])
        self.assertEqual(plan[0].binding, plan[2].binding)
        self.assertEqual(plan[2].binding.voice_revision, 'v1')
        self.assertEqual(plan[2].start, 100+self.c.start)
        self.assertNotEqual(plan[0].delivery, plan[2].delivery)

    def test_mere_address_or_alias_candidate_does_not_cast(self):
        unsafe = replace(self.p2, surface='アオ', person_id='ao', evidence=self.b)
        candidate = Proposal('alias','案内役','ao',self.span('案内役のアオは言った'))
        batch = self.propose(unsafe,candidate)
        self.assertEqual(batch.roster, self.roster)
        result, = plan_turns(actor=self.scope, cast=self.cast,
                             turns=(ReviewedTurn(self.chunk,batch,self.b,None),))
        self.assertEqual(result.person_id,'unknown')
        self.assertIsNone(result.binding)
        with self.assertRaises(InvalidEvidence):
            plan_turns(actor=self.scope,cast=self.cast,
                       turns=(ReviewedTurn(self.chunk,batch,self.b,candidate),))

    def test_invalid_containment_revision_cross_owner_and_nonlocal(self):
        f = Fake([])
        for bad in (replace(self.grant, local_only=False), replace(self.grant, expiry=8),
                    replace(self.grant, text_digest='0'*64), replace(self.grant, scope=Scope('x','book','rev'))):
            with self.assertRaises(AccessDenied):
                propose(actor=self.scope, grant=bad, chunk=self.chunk, roster=self.roster, clock=9, gateway=f)
        self.assertEqual(f.called,[])
        for bad in (replace(self.p1, evidence=Span(0,2,'別名')), replace(self.p1,person_id='fabricated'),
                    replace(self.p1,turn=self.span('案内役のアオは言った'))):
            with self.assertRaises(InvalidEvidence):
                self.propose(bad)

    def test_duplicate_alias_is_not_identity_lookup(self):
        roster = (self.roster[0], replace(self.roster[1], aliases=('案内役',)))
        batch = self.propose(self.p3, replace(self.p3, person_id='midori'), roster=roster)
        result, = plan_turns(actor=self.scope, cast=self.cast,
            turns=(ReviewedTurn(self.chunk,batch,self.c,None),))
        self.assertEqual(result.person_id,'unknown')

    def test_wrong_turn_or_source_replacement_is_rejected(self):
        batch = self.propose(self.p1)
        with self.assertRaises(InvalidEvidence):
            plan_turns(actor=self.scope,cast=self.cast,
                       turns=(ReviewedTurn(self.chunk,batch,self.b,self.p1),))
        with self.assertRaises(AccessDenied):
            plan_turns(actor=self.scope,cast=self.cast,
                       turns=(ReviewedTurn(replace(self.chunk,text=self.text+'別'),batch,self.a,self.p1),))

    def test_strict_local_json_contract(self):
        from dataclasses import asdict
        import json
        self.assertEqual(parse_proposals(json.dumps([asdict(self.p1)])), [self.p1])
        for bad in ('```[]```','[{"kind":"a","kind":"b"}]',
                    '[{"extra":1}]','[]'+' '*100000):
            with self.assertRaises(InvalidEvidence):
                parse_proposals(bad)

    def test_rejects_duplicate_render_turn_and_mismatched_pair(self):
        batch = self.propose(self.p1)
        turn = ReviewedTurn(self.chunk, batch, self.a, self.p1)
        with self.assertRaises(InvalidEvidence):
            plan_turns(actor=self.scope, cast=self.cast, turns=(turn, turn))
        text = self.text.replace('入って」', '入って』')
        improper = replace(self.p1, turn=replace(self.a, quote='「入って』'))
        with self.assertRaises(InvalidEvidence):
            propose(actor=self.scope, grant=replace(self.grant,text_digest=sha256(text.encode()).hexdigest()),
              chunk=replace(self.chunk,text=text), roster=self.roster, clock=9, gateway=Fake([improper]))
