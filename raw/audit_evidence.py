#!/usr/bin/env python3
"""Audit supplied Windows exports without running an experiment or altering inputs.

Example (from repository root):
  python -B notes/research/D4/r3/analysis/audit_evidence.py \
    --evidence-root /path/to/normalized/evidence --repo-root . --output /new/output

The root contains original-pilot/pilot, original-core/core,
r2-followup/validation-rss, aesgcm/results, and the original test/regression
evidence directories. This script regenerates only
audit summaries. It does not execute the sampler, benchmark, or test suite.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
import hashlib
import json
from pathlib import Path
import re

SEEDS = ('data_seed', 'mirror_seed', 'query_seed', 'handle_seed', 'disclosure_seed')
IDENTITY = ('job_id', 'case_id', 'replicate_id', 'measurement', 'environment_label', 'backend', 'sampler')
MATCH = ('dataset_sha256', 'workload_sha256', 'mirror_sha256', 'sampler_randbelow_calls', 'sampler_bit_calls')
COHORTS = (('pilot', 'original-pilot/pilot', 'r1', 'pilot.json'),
           ('core', 'original-core/core', 'r1', 'core.json'),
           ('followup', 'r2-followup/validation-rss', 'r2', 'windows_followup.json'),
           ('aesgcm', 'aesgcm/results', 'r2', 'optional_crypto.json'))


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def jsonl(path):
    return [json.loads(line) for line in Path(path).read_text(encoding='utf-8-sig').splitlines() if line.strip()]


def require(condition, description):
    if not condition:
        raise ValueError(description)


def scalar(value):
    if value is None:
        return ''
    if isinstance(value, (list, tuple, dict)):
        return json.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
    return str(value)


def check_csv(path, expected):
    with path.open(encoding='utf-8-sig', newline='') as stream:
        reader = csv.DictReader(stream)
        actual = list(reader)
        fields = reader.fieldnames
    require(len(actual) == len(expected), f'{path}: row count differs from authoritative job results')
    require(set(fields) == {key for row in expected for key in row}, f'{path}: CSV field set mismatch')
    for number, (a, e) in enumerate(zip(actual, expected), 2):
        require(a == {key: scalar(e.get(key)) for key in fields}, f'{path}:{number}: CSV value mismatch')
    return len(actual)


def check_hashes(recorded, local_root):
    outcomes = []
    for relative, digest in recorded.items():
        raw = (local_root / relative).read_bytes()
        exact = hashlib.sha256(raw).hexdigest()
        # Do not normalize the evidence itself. Hash the precisely specified
        # Windows line-ending transform of reviewed source as a separate check.
        windows = hashlib.sha256(raw.replace(b'\r\n', b'\n').replace(b'\n', b'\r\n')).hexdigest()
        kind = 'byte_exact' if digest == exact else 'reviewed_source_with_CRLF' if digest == windows else 'MISMATCH'
        require(kind != 'MISMATCH', f'Source hash mismatch beyond CRLF: {relative}')
        outcomes.append({'path': relative, 'recorded_sha256': digest, 'repository_sha256': exact, 'match': kind})
    return outcomes


def query_checks(result, row):
    qrows = result.get('queries', [])
    summary = result.get('summary', {})
    groups = defaultdict(dict)
    for q in qrows:
        require(q.get('correct') is True, f"{row['job_id']}: nontrue query correctness")
        key = (q['query_index'], q['timing_repetition'])
        require(q['scheme'] not in groups[key], f"{row['job_id']}: duplicate query/scheme")
        groups[key][q['scheme']] = q
        require(q['network_latency_ns'] is None, 'Unexpected network measurement')
        require([q['q_low'], q['q_high']] == result['workload']['queries'][q['query_index']], 'Workload/query mismatch')
    for key, pair in groups.items():
        require(set(pair) == {'real_only', 'phantomrange'}, f"{row['job_id']}: missing paired query")
        a, b = pair['real_only'], pair['phantomrange']
        fields = ('q_low', 'q_high', 'exact_matches', 'real_aligned_candidates', 'pr_candidates',
                  'atom_alignment_false_positives', 'mirror_added_false_positives', 'total_false_positives')
        require(all(a[k] == b[k] for k in fields), 'Shared paired-query fields differ')
        require(a['distinct_fetches'] == a['real_aligned_candidates'], 'Baseline candidate/fetch mismatch')
        require(b['distinct_fetches'] == b['pr_candidates'], 'PR candidate/fetch mismatch')
        require(a['exact_matches'] + a['atom_alignment_false_positives'] == a['distinct_fetches'], 'Baseline false positives inconsistent')
        require(a['distinct_fetches'] + a['mirror_added_false_positives'] == b['distinct_fetches'], 'Mirror false positives inconsistent')
        require(b['total_false_positives'] == b['atom_alignment_false_positives'] + b['mirror_added_false_positives'], 'Total false positives inconsistent')
        require(a['distinct_fetches'] <= b['distinct_fetches'] <= min(summary['N'], 2*a['distinct_fetches']), 'Fetch bound violated')
    if row['status'] == 'ok':
        require(summary.get('correctness') is True, 'Completed job lacks correctness')
        require(len(qrows) == 2*summary['query_count']*summary['query_repetitions'], 'Incomplete successful query count')
    if 'workload' in result:
        digest = hashlib.sha256(json.dumps(result['workload']['queries'], sort_keys=True, separators=(',', ':')).encode()).hexdigest()
        require(digest == result['workload']['sha256'] == summary['workload_sha256'], 'Workload digest mismatch')
    return len(qrows)


def cohort_audit(name, relative, revision, cfgname, evidence, repo):
    folder = evidence / relative
    env, original, config, plan, summary = [read(folder / p) for p in
        ('environment.json', 'config.original.json', 'config.resolved.json', 'plan.json', 'execution-summary.json')]
    expected_cfg = repo / f'notes/research/D4/{revision}/framework/configs/{cfgname}'
    reviewed = read(expected_cfg)
    config_changes = []
    if name == 'aesgcm':
        for case in reviewed['cases']:
            require(case['measurements'] == ['timing', 'memory'], 'Unexpected reviewed crypto modes')
            case['measurements'] = ['timing', 'rss']
        config_changes = ['Every crypto case changes measurements from timing/memory to timing/rss; no other JSON value changes.']
        supplied_input = evidence/'aesgcm/optional_crypto_rss.json'
        require(read(supplied_input) == reviewed, 'Supplied AES config changed beyond instrumentation modes')
        cfg_bytes = supplied_input.read_bytes()
    else:
        cfg_bytes = expected_cfg.read_bytes()
    require(original == config == reviewed, f'{name}: config values changed beyond declared mode switch')
    variants = {'reviewed_bytes': hashlib.sha256(cfg_bytes).hexdigest(),
                'reviewed_CRLF': hashlib.sha256(cfg_bytes.replace(b'\r\n', b'\n').replace(b'\n', b'\r\n')).hexdigest()}
    require(env['config_sha256'] in variants.values(), f'{name}: input config hash not reviewed form')
    source_checks = check_hashes(env['framework_sha256'], repo/f'notes/research/D4/{revision}/framework')
    refs = check_hashes(env['reference_sha256'], repo)
    require(all(x['match']=='byte_exact' for x in refs), 'Approved D1-D3 sources differ')
    rows = jsonl(folder/'runs.jsonl')
    require(len(rows) == len(plan['jobs']) == summary['planned_jobs'], f'{name}: missing planned jobs')
    require(len({x['job_id'] for x in rows}) == len(rows), 'Duplicate job ID')
    require(dict(Counter(x['status'] for x in rows)) == summary['status_counts'], 'Summary status counts differ')
    expected_jobs=[]
    for case in config['cases']:
        for rep in case['replicates']:
            for mode in case['measurements']:
                expected_jobs.append((case,rep,mode))
    require(len(expected_jobs)==len(rows), 'Config/plan job count differs')
    flat, queries, timings, privacy, statuses = [], [], [], [], []
    same_instance=defaultdict(list)
    all_results={}
    for row, job, (case, rep, mode) in zip(rows, plan['jobs'], expected_jobs):
        jid=f"{case['id']}__{rep['id']}__{mode}"
        require(row['job_id']==job['job_id']==jid, 'Config/plan/ledger ordering mismatch')
        require(job['replicate']==rep, 'Plan seed metadata changed')
        require(all(row[k]==rep[k] for k in SEEDS), 'Ledger seed mismatch')
        require(row['measurement']==job['measurement']==mode, 'Measurement mismatch')
        planned_case={k:v for k,v in case.items() if k not in ('replicates','measurements')}
        require(job['case']==planned_case, 'Plan case config differs')
        require(read(folder/'jobs'/jid/'job.json')==job, 'Job input differs from plan')
        require(row['configured_timeout_seconds']==job['timeout_seconds']==case.get('timeout_seconds',config['default_timeout_seconds']), 'Timeout config mismatch')
        result=read(folder/row['result_path']);all_results[jid]=result
        require(result.get('summary',{})==row['summary'], 'Ledger summary differs from last checkpoint')
        require(result['status']==row['worker_status'] and result['phase']==row['last_phase'], 'Checkpoint phase/status mismatch')
        stderr=(folder/'jobs'/jid/'stderr.txt').read_text(encoding='utf-8-sig')
        stdout=(folder/'jobs'/jid/'stdout.txt').read_text(encoding='utf-8-sig')
        if row['status']=='ok':
            require(row['exit_code']==0 and result['status']=='ok' and result['phase']=='finished' and row['censored'] is False, 'Successful status inconsistency')
        elif row['status']=='timeout':
            require(row['censored'] is True and row['exit_code']!=0 and result['status']=='running', 'Timeout inconsistency')
            require(row['process_wall_seconds']>=row['effective_timeout_seconds'], 'Timeout earlier than deadline')
        elif row['status']=='infeasible':
            require(row['exit_code']==0 and not row['censored'] and result['status']=='infeasible', 'Infeasible status inconsistency')
            require(2*max(case['dataset']['histogram'])>sum(case['dataset']['histogram']), 'Infeasible histogram claim incorrect')
        elif row['status']=='error':
            require(row['exit_code']!=0 and 'PermissionError' in stderr and '[WinError 5]' in stderr and 'tmp.replace(result_path)' in stderr, 'Expected checkpoint error not supported by stderr')
        nquery=query_checks(result,row)
        if mode=='timing':
            require(row['sampled_peak_rss_bytes'] is None and row['rss_samples']==0, 'Timing has RSS measurement')
        if mode=='rss':
            require(row['rss_status']=='sampled' and row['rss_samples']>0 and row['sampled_peak_rss_bytes']>0, 'RSS mode not sampled')
            require(row['summary']['python_tracemalloc_enabled'] is False and row['summary']['python_tracemalloc_peak_bytes'] is None, 'RSS mode traced allocations')
        identity={k:row[k] for k in IDENTITY};identity['parent_status']=row['status']
        item={k:v for k,v in row.items() if k!='summary'};item.update({'summary_'+k:v for k,v in row['summary'].items()});flat.append(item)
        for key,output in [('queries',queries),('timings',timings)]:
            for record in result.get(key,[]):
                if isinstance(record,dict):
                    output.append({**identity,**{('worker_'+k if k in identity else k):v for k,v in record.items()}})
        if 'privacy' in result:privacy.append({**identity,'privacy':result['privacy']})
        same_instance[(row['case_id'],row['replicate_id'])].append(row)
        statuses.append({'cohort':name,'job_id':jid,'case_id':row['case_id'],'replicate_id':row['replicate_id'],'measurement':mode,'status':row['status'],'censored':row['censored'],'configured_timeout_seconds':row['configured_timeout_seconds'],'process_wall_seconds':row['process_wall_seconds'],'last_phase':row['last_phase'],'query_rows':nquery,'rss_status':row['rss_status'],'rss_target_identity':'unverified_Popen_pid_may_be_Windows_venv_redirector' if row['sampled_peak_rss_bytes'] is not None else 'not_measured','stderr_sha256':sha(folder/'jobs'/jid/'stderr.txt'),'stderr_nonempty':bool(stderr),'stdout_nonempty':bool(stdout),**{k:row[k] for k in SEEDS},'source':relative+'/jobs/'+jid+'/result.json'})
    for pair, members in same_instance.items():
        for key in MATCH:
            values=[x['summary'][key] for x in members if key in x['summary']]
            require(not values or all(x==values[0] for x in values), f'{name}: {pair} {key} differs across modes')
    csv_counts={f:check_csv(folder/f, expected) for f,expected in [('runs.csv',flat),('queries.csv',queries),('timings.csv',timings)]}
    require(jsonl(folder/'privacy.jsonl')==privacy, 'Privacy export differs from result files')
    timings_per_case=[]
    for case in config['cases']:
        selected=[r for r in rows if r['case_id']==case['id']]
        timings_per_case.append({'case_id':case['id'],'N':sum(case['dataset']['histogram']),'A':len(case['dataset']['histogram']),'histogram':case['dataset']['histogram'],'backend':case['backend'],'sampler':case['sampler'],'planned_seed_replicates':len(case['replicates']),'modes':case['measurements'],'status_by_mode':{m:dict(Counter(r['status'] for r in selected if r['measurement']==m)) for m in case['measurements']}})
    # Publish the executable kind needed for the PID caveat, without copying
    # the author's unrelated home-directory prefix. Original JSON is untouched.
    reported_executable = env.pop('python_executable', '')
    env['python_executable_suffix'] = '/'.join(reported_executable.replace('\\', '/').split('/')[-3:])
    env['executable_path_note'] = 'Absolute directory prefix omitted in derived report; exact original environment bytes are preserved and hashed.'
    return {'cohort':name,'source_directory':relative,'source_revision':revision,'environment':env,'exported_environment_sha256':sha(folder/'environment.json'),'environment_note':'git_dirty is recorded, but recorded framework hashes match reviewed source bytes or exact CRLF transform; no repository-status snapshot identifies the cause. A dirty flag alone is not evidence of semantic code modification.','source_hash_checks':source_checks,'approved_reference_hash_checks':refs,'input_config_hash':env['config_sha256'],'input_config_hash_match':next(k for k,v in variants.items() if v==env['config_sha256']),'exported_original_config_sha256':sha(folder/'config.original.json'),'exported_resolved_config_sha256':sha(folder/'config.resolved.json'),'exported_config_values_match_reviewed_with_listed_changes':True,'explicit_configuration_changes':config_changes,'planned_jobs':len(rows),'status_counts':dict(Counter(x['status'] for x in rows)),'csv_verified_rows':csv_counts,'all_exported_query_rows_correct':True,'planned_case_seed_pairs':len(same_instance),'case_seed_pairs_are_not_all_independent':True,'independence_note':'Same replicate seeds are reused across some histogram/sampler cells, so report per-cell independent repeats; timing/memory/RSS and query replays are not extra independent datasets. Followup reuses selected original Core seeds.','case_matrix':timings_per_case,'privacy_export_rows':len(privacy)},statuses,rows


def normalized_text(text,task):
    text=text.replace('\r\n','\n').replace('\r','\n')
    if task=='D1':return '\n'.join(x for x in text.split('\n') if not x.startswith('Environment: '))
    i=text.index('{\n');body=json.loads(text[i:]);body.pop('environment',None)
    return text[:i]+json.dumps(body,sort_keys=True)


def check_regression(evidence,repo):
    root=evidence/'r2-followup';unit=read(root/'tests/tests.json');text=(root/'tests/tests.txt').read_text(encoding='utf-8-sig')
    require(unit['tests_run']==62 and unit['failures']==unit['errors']==unit['skipped']==0 and unit['successful'], 'Unit report differs')
    require(len(re.findall(r'\.\.\. ok$',text,re.M))==62 and 'Ran 62 tests' in text and text.rstrip().endswith('OK'),'Unit text does not substantiate 62 passes')
    unit_hashes=check_hashes(unit['source_hashes'],repo/'notes/research/D4/r2/framework')
    checks = passed_regression(root/'regression', repo)
    return {'unit_tests':{'run':62,'passed':62,'skipped':0,'source_hash_checks':unit_hashes,'text_independently_counted':True},'regression':checks}


def passed_regression(directory, repo):
    reg=read(directory/'regression.json');checks=[]
    for row in reg['checks']:
        task=row['task'];reference=repo/f'notes/research/{task}/r1';actual=directory/task
        for name,h in row['reference_sha256'].items():require(sha(reference/name)==h,'Regression reference hash mismatch')
        jname='interface-verification.json' if task=='D2' else 'verification-results.json'
        tname='interface-verification.txt' if task=='D2' else 'verification-output.txt'
        a,b=read(actual/jname),read(reference/jname);a.pop('environment',None);b.pop('environment',None)
        require(a==b,'Mathematical regression JSON differs')
        at=(actual/tname).read_text(encoding='utf-8-sig');bt=(reference/tname).read_text(encoding='utf-8-sig')
        require(normalized_text(at,task)==normalized_text(bt,task),'Mathematical regression text differs')
        require((actual/'stdout.txt').read_text(encoding='utf-8-sig')==at,'Regression stdout differs from result')
        require((actual/'stderr.txt').read_bytes()==b'','Regression stderr nonempty')
        require(row['status']=='passed' and row['returncode']==0,'Regression report not passed')
        checks.append({'task':task,'raw_json_sha256':sha(actual/jname),'raw_text_sha256':sha(actual/tname),'mathematical_json_and_text_match':True,'normalization':'Only environment metadata and line endings excluded; no benchmark run launched.'})
    require({x['task'] for x in checks}=={'D1','D2','D3'} and reg['passed'],'Incomplete regression evidence')
    return checks


def pilot_history(evidence, repo):
    root=evidence/'original-pilot';history=[]
    for name in ['tests','tests-recheck']:
        report=read(root/name/'tests.json');text=(root/name/'tests.txt').read_text(encoding='utf-8-sig')
        expected=(1,10) if name=='tests' else (1,0)
        require((report['failures'],report['errors'])==expected and report['tests_run']==46 and not report['successful'], 'Historical failed unit status changed')
        require(len(re.findall(r'^FAIL:',text,re.M))==report['failures'] and len(re.findall(r'^ERROR:',text,re.M))==report['errors'],'Historical unit log counts differ')
        require('test_budget_retains_unlaunched_jobs' in text and "['budget_not_run', 'budget_not_run']" in text, 'Historical budget failure evidence missing')
        if name=='tests':
            failures=re.findall(r'Approved reference has changed: ([^;]+); expected ([0-9a-f]{64}), got ([0-9a-f]{64})',text)
            require(len(failures)==10,'Initial reference hash failure count differs')
            for path,expected,actual in failures:
                require(sha(repo/path)==expected,'Unexpected reference expected hash')
                require(check_hashes({path:actual},repo)[0]['match']=='reviewed_source_with_CRLF','Initial error not explained by CRLF')
        hashes=check_hashes(report['source_hashes'],repo/'notes/research/D4/r1/framework')
        history.append({'directory':'original-pilot/'+name,'run':46,'failures':report['failures'],'errors':report['errors'],'status':'failed_preserved','source_hash_checks':hashes})
    early=read(root/'regression-195930/regression.json')
    require(not early['passed'] and len(early['checks'])==3,'Historical failed regression status changed')
    for row in early['checks']:
        require(row['status']=='reference_hash_mismatch' and row['command'] is None,'Initial regression was unexpectedly executed')
        check_hashes(row['reference_sha256'],repo/f"notes/research/{row['task']}/r1")
    return {'unit_history':history,'initial_regression':{'directory':'original-pilot/regression-195930','status':'reference_hash_mismatch_preserved','tasks':['D1','D2','D3'],'explanation':'Recorded mismatched reference-output hashes are exactly the CRLF form of approved output files; execution was stopped by the byte-hash guard.'},'final_regression':passed_regression(root/'regression-final-200725',repo)}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--evidence-root',type=Path,required=True);p.add_argument('--repo-root',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    args=p.parse_args();evidence=args.evidence_root.resolve();repo=args.repo_root.resolve()
    require(not args.output.exists(),'Output directory already exists; use a new path')
    outputs=[];statuses=[];all_rows={}
    for name,relative,revision,cfgname in COHORTS:
        out,rows,ledger=cohort_audit(name,relative,revision,cfgname,evidence,repo);outputs.append(out);statuses.extend(rows);all_rows[name]={r['job_id']:r for r in ledger}
    matched=[]
    for jid,row in all_rows['followup'].items():
        old=all_rows['core'][jid.replace('__rss','__timing')]
        fields=[k for k in MATCH if k in row['summary'] and k in old['summary']]
        require(all(row['summary'][k]==old['summary'][k] for k in fields),'Followup does not match original selected seed/input')
        require(all(row[k]==old[k] for k in SEEDS),'Followup seed changed')
        matched.append({'followup_job':jid,'original_core_job':old['job_id'],'verified_fields':fields,'original_status_preserved':old['status']})
    aes_backend_matches=[]
    for jid,row in all_rows['aesgcm'].items():
        if row['case_id'].startswith('encrypted_') and row['measurement']=='timing':
            other=all_rows['aesgcm'][jid.replace('encrypted_','records_',1)]
            require(all(row['summary'][k]==other['summary'][k] for k in MATCH),'AES backend input/mirror/workload mismatch')
            require(all(row[k]==other[k] for k in SEEDS),'AES backend seeds differ')
            aes_backend_matches.append({'encrypted_job':jid,'records_job':other['job_id'],'matched_fields':list(MATCH),'same_dataset_seed_not_an_additional_independent_sample':True})
    inventory=[]
    extraction=evidence/'extraction-manifest.json'
    if extraction.exists():
        for archive in read(extraction):
            folder=evidence/Path(archive['extracted_root']).name
            for m in archive['members']:
                require(sha(folder/m['relative_path'])==m['sha256'],'Extracted original bytes changed')
            original=Path(archive['archive'])
            if original.exists():require(sha(original)==archive['sha256'],'Original ZIP identity changed')
            inventory.append({'archive_name':original.name,'sha256':archive['sha256'],'file_members':len(archive['members']),'original_location':str(original),'raw_files_verified_unchanged':True})
    report={'status':'FOUR_COHORTS_VERIFIED_RSS_TARGET_IDENTITY_UNRESOLVED','scope':'Read-only reanalysis of supplied Windows exports; no new experiment executed.','missing_required_raw_packages':[],'archive_inventory':inventory,'cohorts':outputs,'original_core_to_followup_matches':matched,'aes_record_only_to_encrypted_backend_matches':aes_backend_matches,'windows_test_and_regression_checks':check_regression(evidence,repo),'pilot_failed_and_successful_test_history':pilot_history(evidence,repo),'rss_warning':'RSS status/sample counts verify that Popen.pid was sampled, not that it was the actual Python worker. Windows venv launcher can redirect to a child interpreter; actual worker PID/process tree is not recorded. Do not report these values as verified whole-worker or per-scheme peak RSS.','source_lineage':{'job_ledger':'runs.jsonl plus plan.json/config.resolved.json','job_results':'jobs/<job_id>/result.json','csv_exports':'runs.csv, queries.csv, timings.csv independently reconstructed from raw job JSON','privacy':'privacy.jsonl compared exactly to job JSON','logs':'per-job stdout.txt and stderr.txt; failed original retained'}}
    args.output.mkdir(parents=True)
    (args.output/'integrity.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    with (args.output/'integrity-job-status.csv').open('w',newline='',encoding='utf-8') as f:
        w=csv.DictWriter(f,fieldnames=list(statuses[0]));w.writeheader();w.writerows(statuses)
    print(json.dumps({'status':report['status'],'cohorts':[{k:c[k] for k in ['cohort','planned_jobs','status_counts','csv_verified_rows']} for c in outputs],'unit_tests_passed':62,'regressions':'D1/D2/D3 PASS'},indent=2))


if __name__=='__main__':main()
