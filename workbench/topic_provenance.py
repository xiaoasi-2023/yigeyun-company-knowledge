"""Bind local topic links to registered immutable source revisions on publish."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
from urllib.parse import unquote

from workbench.common import ROOT, save_json
from workbench.topics import topic_files


def freeze_topic_provenance(memory, root=ROOT):
    root=Path(root);workspace=root.parent.resolve()
    destination=root/'state/topic-provenance.json'
    previous=json.loads(destination.read_text(encoding='utf-8')) if destination.is_file() else {'topics':{}}
    if not isinstance(previous,dict) or not isinstance(previous.get('topics'),dict):
        raise ValueError('Invalid topic provenance manifest; preserve it for inspection')
    files=topic_files(root);reverse={p.resolve() for p in files.values()}
    sources={s['path']:s for s in memory.sources() if s.get('path')}
    topics={};snapshots={};revision_cache={};unresolved=[]
    def snapshot(identifier,revision):
        key=identifier,revision
        if key not in snapshots:snapshots[key]=memory.snapshot(*key)
        return snapshots[key]
    for identifier,path in files.items():
        text=path.read_text(encoding='utf-8');references={}
        old=previous['topics'].get(identifier,{}).get('references',{})
        for match in re.finditer(r'\[[^\]\n]*\]\(([^)\n]+)\)',text):
            href=match[1].strip().strip('<>');relative,_,anchor=href.partition('#')
            if not relative or re.match(r'[a-zA-Z]+:',relative):continue
            target=(path.parent/unquote(relative)).resolve()
            if target in reverse or not target.is_relative_to(workspace):continue
            relative_path=target.relative_to(workspace).as_posix();source=sources.get(relative_path)
            if not source:continue
            revision=source['revision']
            if href in old and old[href].get('source_id')==source['id'] and old[href].get('path')==relative_path:
                revision=old[href]['revision']
            # Explicit adjacent source revisions override current scan selection.
            end=text.find('\n',match.end());line_tail=text[match.end():end if end>=0 else len(text)]
            # Image hashes in later table cells are not source revision declarations.
            adjacent=re.split(r'\||\[',line_tail,maxsplit=1)[0]
            declared=re.search(r'`([a-f0-9]{16,64})`',adjacent)
            if declared and not revision.startswith(declared[1]):
                key=source['id'],declared[1]
                if key not in revision_cache:
                    with memory.db() as db:
                        found=db.execute('SELECT revision FROM revisions WHERE source_id=? AND revision LIKE ?',
                            (source['id'],declared[1]+'%')).fetchall()
                    revision_cache[key]=[r[0] for r in found]
                matches=revision_cache[key]
                if len(matches)!=1:
                    unresolved.append(dict(topic=identifier,href=href,declared_revision=declared[1]));continue
                revision=matches[0]
            raw=snapshot(source['id'],revision)['content']
            line=int(anchor[1:]) if re.fullmatch(r'L\d+',anchor) else 1
            if not 1<=line<=raw.count('\n')+1:
                unresolved.append(dict(topic=identifier,href=href,reason='line outside selected revision'));continue
            references[href]=dict(source_id=source['id'],path=relative_path,revision=revision)
        topics[identifier]=dict(content_sha256=hashlib.sha256(text.encode('utf-8')).hexdigest(),references=references)
    if unresolved:
        save_json(root/'state/topic-provenance-unresolved.json',dict(unresolved=unresolved))
        raise ValueError('Topic revision declarations need resolution before publication')
    manifest=dict(schema_version=1,frozen_at=datetime.now(timezone.utc).isoformat(),topics=topics,
        reference_count=sum(len(t['references']) for t in topics.values()),
        policy='Registered snapshot evidence; never automatic business approval or execution authority')
    save_json(destination,manifest)
    return dict(topics=len(topics),references=manifest['reference_count'])
