"""Conflict-protected v2 project snapshot restore; never restore arbitrary paths."""
import hashlib
import json
import os
from pathlib import Path
import re
import context_io


def verified_backup(root, entry):
    previous = entry.get('backup_file')
    if not previous:
        if entry.get('existed'):
            raise RuntimeError('missing backup file')
        return b''
    if Path(previous).name != previous:
        raise RuntimeError('unsafe backup file')
    src = root / previous
    context_io.guard(src)
    data = src.read_bytes()
    if hashlib.sha256(data).hexdigest() != entry['sha256']:
        raise RuntimeError('backup digest mismatch')
    return data


def restore(pc, repo, backup, dry_run, force):
    if not re.fullmatch(r'[A-Za-z0-9_-]+', backup):
        raise RuntimeError('invalid backup name')
    root = Path(pc.backups_root(repo)) / backup
    context_io.guard(root)
    manifest = json.loads((root/'manifest.json').read_text())
    if manifest.get('version') != context_io.MANIFEST_VERSION:
        raise RuntimeError('backup version mismatch')
    # A corrupt earlier entry must not be discovered after restoring later ones.
    originals = [verified_backup(root, entry) for entry in manifest['entries']]
    state = pc.load_state(repo)
    recovery = pc.ProjectBackup(repo)
    done=skipped=0
    global_paths = {os.path.join(os.path.realpath(os.path.expanduser('~')), p[2:]) for p in pc.GLOBAL_TRUST_CONFIG.values()}
    for entry, raw_before in zip(reversed(manifest['entries']), reversed(originals)):
        target = os.path.abspath(entry['original_path'])
        cid = entry.get('component','')
        if entry['kind'] == 'config_block':
            pieces=cid.split('::')
            if len(pieces)!=3 or pieces[1] not in pc.CLIENTS or pieces[2] not in pc.MANAGED_IDS:
                raise RuntimeError('invalid component identity')
            checkout=os.path.abspath(os.path.join(repo,pieces[0]))
            expected=os.path.join(checkout,pc.CLIENTS[pieces[1]])
            if target != expected: raise RuntimeError('manifest target outside component identity')
            known = state.get('components', {}).get(cid, {}).get('path')
            related = os.path.realpath(checkout) == os.path.realpath(repo)
            if not related:
                import subprocess
                common=[]
                for ck in (repo,checkout):
                    p=subprocess.run(['git','-C',ck,'rev-parse','--git-common-dir'],capture_output=True,text=True)
                    if p.returncode != 0: break
                    common.append(os.path.realpath(os.path.join(ck,p.stdout.strip())))
                related = len(common)==2 and common[0]==common[1]
            if not related and known != target:
                raise RuntimeError('external checkout lacks Git relation or ledger provenance')
            pc.guard_target(checkout, pc.CLIENTS[pieces[1]])
            if entry['block']['begin'] != pc.markers_for(pieces[2])[0] or entry['block']['end'] != pc.markers_for(pieces[2])[1]:
                raise RuntimeError('manifest marker mismatch')
        elif entry['kind'] == 'trust':
            if target not in global_paths or not cid.startswith(('trust::','trust-cleanup::')):
                raise RuntimeError('manifest trust target outside authorized config')
        else:
            raise RuntimeError('unsupported snapshot kind')
        context_io.guard(target)
        observed=context_io.fingerprint(target)
        text,nl=pc._read_for_edit(target)
        pc.validate_toml(text,target)
        new_text=text
        try:
            if entry['kind']=='trust':
                block=entry['block']
                if 'table_before' in block:
                    key=block['path']
                    if not isinstance(key,str) or not os.path.isabs(key) or block.get('begin') != pc._project_table_header(key):
                        raise RuntimeError('trust key/header mismatch')
                    # A trust snapshot may only change its named project table.
                    for fragment in (block['table_before'],block['table_after']):
                        parsed=pc.load_toml_parser().loads(fragment)
                        if parsed and (set(parsed)!={'projects'} or set(parsed['projects'])!={key}):
                            raise RuntimeError('trust snapshot contains unrelated sections')
                    current=pc._trust_table(text,key)
                    if current != block['table_after'] and not force: raise RuntimeError('trust table changed after apply')
                    new_text=pc._replace_trust_table(text,key,block['table_before'])
                else:
                    reason=context_io.restore_guard(entry)
                    if reason and not force: raise RuntimeError(reason)
                    new_text=raw_before.decode('utf-8')
            else:
                block=entry['block']; begin,end=block['begin'],block['end']
                current=context_io.extract_block(text,begin,end)
                before=block['previous_body']; applied=block.get('applied_body')
                # Removal snapshots from legacy versions recorded None after write.
                if current != applied and not force:
                    raise RuntimeError('managed block changed after apply')
                if current is None and before is None:
                    print('  already absent: '+target); skipped+=1; continue
                lines=text.splitlines(keepends=True)
                if current is not None:
                    b=next(i for i,l in enumerate(lines) if l.strip()==begin)
                    e=next(i for i,l in enumerate(lines[b+1:],b+1) if l.strip()==end)
                    stop=e+1
                    if before is None and block.get('inserted_blank_after') and stop<len(lines) and not lines[stop].strip(): stop+=1
                    replacement=[] if before is None else pc._build_block_lines(begin,before,end,nl)
                    lines[b:stop]=replacement
                elif before is not None:
                    hit=pc._detect_table_line(lines)
                    insert=pc._build_block_lines(begin,before,end,nl)
                    if hit is not None:
                        lines[hit:hit]=insert+([nl] if block.get('inserted_blank_after') else [])
                    else:
                        lines.extend(insert)
                new_text=''.join(lines)
            pc.validate_toml(new_text,target)
            changed=new_text != text
            recovery_entry=None
            if force and not dry_run:
                # Force can discard edits that no apply snapshot contains.
                # Save those bytes and the current component record first,
                # using a normal v2 snapshot that can itself be restored.
                recovery_block=dict(block)
                if entry['kind']=='config_block':
                    recovery_block['previous_body']=current
                    recovery_block['applied_body']=None
                    recovery_block['inserted_blank_after']=state.get('components',{}).get(cid,{}).get('inserted_blank_after',False)
                elif 'table_before' in block:
                    recovery_block['table_before']=pc._trust_table(text,key)
                    recovery_block['table_after']=pc._trust_table(new_text,key)
                current_state=state.get('components',{})
                recovery_entry=recovery.save(target,component=cid,kind=entry['kind'],block=recovery_block,
                                             state_before={cid:dict(current_state[cid])} if cid in current_state else {})
                print('  recovery backup: '+recovery.dir)
            if not dry_run and changed:
                # A newly-created native file can be removed only if it has no
                # added user content; otherwise retain that content as a file.
                if not entry['existed'] and new_text.strip()=='':
                    if context_io.fingerprint(target)!=observed: raise RuntimeError('restore target drift')
                    os.unlink(target)
                else:
                    context_io.atomic_write(target,new_text,observed)
            if recovery_entry is not None:
                recovery.mark_written(recovery_entry)
            if not dry_run:
                before_state=entry.get('state_before') or {}
                if before_state: state.setdefault('components',{}).update(before_state)
                else: state.get('components',{}).pop(cid,None)
            done+=1
            print('  '+('would restore ' if dry_run else 'restored ')+target)
        except OSError:
            # A failed recovery backup must abort before any further writes.
            print(f'  restore stopped at {target} after {done} completed. Review --restore {backup} --dry-run')
            if done and not dry_run:
                pc.save_state(repo, state)
            raise
        except RuntimeError as exc:
            skipped+=1
            print(f'  restore blocked: {target}: {exc}')
    if not dry_run: pc.save_state(repo,state)
    print('restore done=%s skipped=%s' % (done,skipped))
    if skipped:
        print(f'Keep the snapshot and reconcile conflicts before retrying --restore {backup} --dry-run')
    return 1 if skipped else 0
