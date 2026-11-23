"""Audit supplied Windows structural/timing exports; no benchmarks or sampling.

Each primary summary is per completed timing job (one case/seed), with explicit
planned/completed counts. Other instrumentation and failed jobs stay in ledgers.
"""
from __future__ import annotations
import argparse
from collections import Counter, defaultdict
import csv
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import statistics

COHORTS = {'pilot':'original-pilot/pilot', 'core': 'original-core/core', 'followup': 'r2-followup/validation-rss', 'aesgcm':'aesgcm/results'}
NUMERIC = ('query_index','timing_repetition','q_low','q_high','query_width','cover_nodes',
           'posting_occurrences','distinct_fetches','exact_matches','atom_alignment_false_positives',
           'mirror_added_false_positives','total_false_positives','real_aligned_candidates','pr_candidates',
           'local_pipeline_ns','token_gen_ns','posting_search_ns','union_ns','record_fetch_ns',
           'decrypt_unpad_filter_ns','response_serialized_bytes')
SUMMARY_FIELDS = ('baseline_setup_total_ns','phantom_setup_total_ns','sample_mirror_ns',
                  'baseline_pointers','phantom_pointers','baseline_pointer_bytes','phantom_pointer_bytes',
                  'baseline_map_serialized_bytes','phantom_map_serialized_bytes',
                  'baseline_record_store_serialized_bytes','phantom_record_store_serialized_bytes',
                  'public_parameters_json_bytes','baseline_three_component_serialized_bytes',
                  'phantom_three_component_serialized_bytes','rejection_attempts','baseline_emm_serialized_bytes','phantom_emm_serialized_bytes','baseline_record_ciphertext_bytes','phantom_record_ciphertext_bytes')

def sha(path): return hashlib.sha256(path.read_bytes()).hexdigest()
def load(path): return json.loads(path.read_text(encoding='utf-8'))
def rows(path): return [json.loads(s) for s in path.read_text(encoding='utf-8').splitlines()]
def write_csv(path, data):
    fields=list(dict.fromkeys(k for r in data for k in r))
    with path.open('w', newline='', encoding='utf-8') as f:
        w=csv.DictWriter(f,fieldnames=fields,lineterminator='\n');w.writeheader();w.writerows(data)
def exact_mean(values):
    v=Fraction(sum(values),len(values));return {'numerator':v.numerator,'denominator':v.denominator,'value':float(v)}
def numeric_range(values):
    good=[v for v in values if v is not None]
    return {'min':min(good),'max':max(good),'median':statistics.median(good),'n':len(good)} if good else None

def analyze(evidence, output):
    output.mkdir(parents=True, exist_ok=True)
    jobs_out=[];query_out=[];memory=[];findings=[];source=[];query_checks=0;small_pointer_checks=0
    for cohort, rel in COHORTS.items():
        root=evidence/rel
        config=load(root/'config.resolved.json');cases={c['id']:c for c in config['cases']}
        run_rows=rows(root/'runs.jsonl'); ledger={r['job_id']:r for r in run_rows}
        for filename in ('runs.jsonl','queries.csv','timings.csv','config.resolved.json'):
            source.append({'cohort':cohort,'path':rel+'/'+filename,'sha256':sha(root/filename)})
        q_by_job=defaultdict(list)
        with (root/'queries.csv').open(newline='',encoding='utf-8') as f:
            for line_no,row in enumerate(csv.DictReader(f),2):
                for key in NUMERIC: row[key]=int(row[key])
                row['_source_line']=line_no;q_by_job[row['job_id']].append(row)
        for line_no,row in enumerate(run_rows,1):
            s=row['summary'];case=cases[row['case_id']];hist=case['dataset']['histogram'];n=sum(hist);a=len(hist)
            d=(a-1).bit_length();bounds=case['dataset'].get('boundaries');backend=row['backend']
            ciphertext_overhead=28 if backend!='logical' else 0
            if bounds is None:
                width=case['dataset'].get('atom_width',100);start=case['dataset'].get('domain_start',0)
                bounds=[start+width*i for i in range(a+1)]
            assert s['N']==n and s['A']==a and json.loads(s['histogram_json'])==hist
            p=(128+(max(n,2)-1).bit_length()+7)//8
            node_count=sum((a+(1<<(d-level))-1)//(1<<(d-level)) for level in range(d+1))
            label_width=max(1,(d.bit_length()+7)//8)+max(1,(d+7)//8)
            result=load(root/row['result_path'])
            assert result['summary']==s
            for prefix in ('baseline','phantom'):
                if prefix+'_pointers' not in s:continue
                count=s[prefix+'_pointers']
                assert (count==n*(d+1)) if prefix=='baseline' else (n*(d+1)<=count<=n*(2*d+1))
                assert s[prefix+'_pointer_bytes']==count*p
                assert s[prefix+'_map_serialized_bytes']==12+node_count*(16+label_width)+count*p
                assert s[prefix+'_record_store_serialized_bytes']==28+n*(p+8+case['pad_bytes']+ciphertext_overhead)
                if backend=='encrypted':assert s[prefix+'_emm_serialized_bytes']==24+node_count*(80+label_width)+count*p
                else:assert s[prefix+'_emm_serialized_bytes'] is None
                if backend!='logical':assert s[prefix+'_record_ciphertext_bytes']==n*(case['pad_bytes']+28)
                else:assert s[prefix+'_record_ciphertext_bytes'] is None
                if prefix+'_three_component_serialized_bytes' in s:
                    pp={'N':n,'boundaries':bounds,'histogram':hist,'tree_depth':d,'padding_bits':case['pad_bytes']*8}
                    ppbytes=len(json.dumps(pp,separators=(',',':'),sort_keys=True).encode())
                    assert s['public_parameters_json_bytes']==ppbytes
                    assert s[prefix+'_three_component_serialized_bytes']==s[prefix+('_emm_serialized_bytes' if backend=='encrypted' else '_map_serialized_bytes')]+s[prefix+'_record_store_serialized_bytes']+ppbytes
            if s.get('sample_mirror_ns') is not None:assert s['phantom_setup_total_ns']>=s['sample_mirror_ns']>=0
            if 'small_instance' in result:
                alpha=result['small_instance']['alpha'];mu=result['small_instance']['mirror']
                count=0
                for level in range(d+1):
                    size=1<<(d-level)
                    for start in range(0,a,size):
                        count+=sum(start<=x<min(start+size,a) or start<=y<min(start+size,a) for x,y in zip(alpha,mu))
                assert count==s['phantom_pointers'];small_pointer_checks+=1
            entry={'cohort':cohort,'job_id':row['job_id'],'case_id':row['case_id'],'replicate_id':row['replicate_id'],
                   'measurement':row['measurement'],'status':row['status'],'censored':row['censored'],
                   'N':n,'A':a,'histogram':json.dumps(hist,separators=(',',':')),'sampler':row['sampler'],
                   'backend':row['backend'],'configured_timeout_seconds':row['configured_timeout_seconds'],
                   'process_wall_seconds':row['process_wall_seconds'],'dataset_sha256':s.get('dataset_sha256'),
                   'workload_sha256':s.get('workload_sha256'),'mirror_sha256':s.get('mirror_sha256'),
                   'source_file':rel+'/runs.jsonl','source_line':line_no,
                   'source_job_result':rel+'/'+row['result_path'],
                   **{key:s.get(key) for key in SUMMARY_FIELDS}}
            jobs_out.append(entry)
            memory.append({key:entry[key] for key in ('cohort','job_id','case_id','replicate_id','measurement','status','censored','process_wall_seconds')} |
                          {key:row.get(key) for key in ('sampled_peak_rss_bytes','rss_samples','rss_status','rss_poll_seconds')} |
                          {key:s.get(key) for key in ('python_tracemalloc_current_bytes','python_tracemalloc_peak_bytes','python_tracemalloc_enabled','python_tracemalloc_metadata_bytes')} |
                          {'rss_process_identity_verified':False,'rss_scope_caution':'Popen.pid only; Windows venv redirector may be monitored instead of interpreter child. Actual worker PID/tree was not recorded.'})
            raw_queries=result.get('queries',[]);qrows=q_by_job[row['job_id']]
            assert len(raw_queries)==len(qrows)
            grouped=defaultdict(dict)
            for q in qrows:
                assert q['parent_status']==row['status'] and q['measurement']==row['measurement']
                assert q['correct']=='True'
                m=sum(v for i,v in enumerate(hist) if bounds[i]<=q['q_high'] and bounds[i+1]>q['q_low'])
                assert q['real_aligned_candidates']==m
                assert 0<=q['exact_matches']<=m
                assert m<=q['pr_candidates']<=min(n,2*m)
                assert q['atom_alignment_false_positives']==m-q['exact_matches']
                assert q['mirror_added_false_positives']==q['pr_candidates']-m
                assert q['total_false_positives']==q['atom_alignment_false_positives']+q['mirror_added_false_positives']
                assert q['distinct_fetches']==(m if q['scheme']=='real_only' else q['pr_candidates'])
                assert q['posting_occurrences']==m if q['scheme']=='real_only' else q['posting_occurrences']<=2*m
                assert q['posting_occurrences']>=q['distinct_fetches']
                assert q['response_serialized_bytes']==20+q['distinct_fetches']*(p+8+case['pad_bytes']+ciphertext_overhead)
                assert q['local_pipeline_ns']>=sum(q[k] for k in ('token_gen_ns','posting_search_ns','union_ns','record_fetch_ns','decrypt_unpad_filter_ns'))
                assert not q['network_latency_ns']
                if backend=='logical':assert not q['record_ciphertext_response_bytes']
                else:assert int(q['record_ciphertext_response_bytes'])==q['distinct_fetches']*(case['pad_bytes']+28)
                if backend=='encrypted':assert int(q['token_payload_bytes'])==q['cover_nodes']*(68+label_width)
                else:assert not q['token_payload_bytes']
                for key in NUMERIC+('correct','scheme'):
                    original=next(v for v in raw_queries if v['query_index']==q['query_index'] and v['timing_repetition']==q['timing_repetition'] and v['scheme']==q['scheme'])
                    assert str(original[key])==str(q[key]),(row['job_id'],key)
                grouped[q['query_index'],q['timing_repetition']][q['scheme']]=q;query_checks+=1
            for pair in grouped.values():
                assert set(pair)=={'real_only','phantomrange'}
                for key in ('q_low','q_high','exact_matches','atom_alignment_false_positives','mirror_added_false_positives','total_false_positives','real_aligned_candidates','pr_candidates'):
                    assert pair['real_only'][key]==pair['phantomrange'][key]
            if not qrows:continue
            # Non-timing results remain in this detailed export, never pooled.
            for scheme in ('real_only','phantomrange'):
                qr=[q for q in qrows if q['scheme']==scheme]
                first=[q for q in qr if q['timing_repetition']==0]
                assert len(first)==case['queries']['count']
                perquery=defaultdict(list)
                for q in qr:perquery[q['query_index']].append(q)
                for repeated in perquery.values():
                    assert len(repeated)==case.get('query_repetitions',2)
                    for key in ('distinct_fetches','exact_matches','atom_alignment_false_positives','mirror_added_false_positives','posting_occurrences'):
                        assert len({q[key] for q in repeated})==1
                out={'cohort':cohort,'job_id':row['job_id'],'case_id':row['case_id'],'replicate_id':row['replicate_id'],
                     'measurement':row['measurement'],'status':row['status'],'N':n,'A':a,'sampler':row['sampler'],
                     'backend':backend,'scheme':scheme,'query_count':len(first),'timing_observations':len(qr),
                     'source_file':rel+'/queries.csv','source_lines':','.join(str(q['_source_line']) for q in qr)}
                for key in ('distinct_fetches','exact_matches','atom_alignment_false_positives','mirror_added_false_positives','posting_occurrences'):
                    avg=exact_mean([q[key] for q in first]);out['mean_'+key]=avg['value'];out['mean_'+key+'_fraction']=f"{avg['numerator']}/{avg['denominator']}"
                out['mean_local_pipeline_ns']=exact_mean([q['local_pipeline_ns'] for q in qr])['value']
                query_out.append(out)
        findings.append({'cohort':cohort,'planned':len(run_rows),'statuses':dict(Counter(x['status'] for x in run_rows)),
                         'query_rows_checked':sum(len(x) for x in q_by_job.values()),'recorded_correctness_flags':True})
    aggregates=[]
    for cohort,case in sorted({(r['cohort'],r['case_id']) for r in jobs_out}):
        planned=[r for r in jobs_out if r['cohort']==cohort and r['case_id']==case and r['measurement']=='timing']
        good=[r for r in planned if r['status']=='ok'];ref=planned[0]
        values={key:numeric_range([r[key] for r in good]) for key in SUMMARY_FIELDS}
        ag={'cohort':cohort,'case_id':case,'N':ref['N'],'A':ref['A'],'histogram':ref['histogram'],'sampler':ref['sampler'],
            'planned_timing_seed_replicates':len(planned),'completed_timing_seed_replicates':len(good),
            'status_counts':dict(Counter(r['status'] for r in planned)), 'completed_only_ranges':values}
        for scheme in ('real_only','phantomrange'):
            qs=[q for q in query_out if q['cohort']==cohort and q['case_id']==case and q['measurement']=='timing' and q['status']=='ok' and q['scheme']==scheme]
            ag[scheme+'_per_seed_query_means']={k:numeric_range([q[k] for q in qs]) for k in ('mean_distinct_fetches','mean_exact_matches','mean_atom_alignment_false_positives','mean_mirror_added_false_positives','mean_local_pipeline_ns')}
        aggregates.append(ag)
    compact=[]
    for ag in aggregates:
        if ag['cohort']!='core' or ag['case_id'] not in {'balanced8','conditional32','conditional128','coarse128','rejection2000','rejection10000'}:continue
        r=ag['completed_only_ranges']
        compact.append({'cohort':'core','case_id':ag['case_id'],'N':ag['N'],'A':ag['A'],'sampler':ag['sampler'],
            'completed_timing_seeds':ag['completed_timing_seed_replicates'],'planned_timing_seeds':ag['planned_timing_seed_replicates'],
            **{key+'_'+edge:r[key][edge] for key in ('baseline_pointers','phantom_pointers','baseline_three_component_serialized_bytes','phantom_three_component_serialized_bytes') for edge in ('min','max')},
            'byte_scope':'canonical plaintext map + padded plaintext record store + public-parameter JSON; not encrypted EMM/system bytes'})
    write_csv(output/'costs-compact-table.csv',compact)
    crypto=[]
    for job in jobs_out:
        if job['cohort']!='aesgcm' or job['measurement']!='timing':continue
        data=dict(job)
        for scheme in ('real_only','phantomrange'):
            q=next(q for q in query_out if q['cohort']=='aesgcm' and q['job_id']==job['job_id'] and q['scheme']==scheme)
            for key in ('mean_local_pipeline_ns','mean_distinct_fetches','mean_exact_matches','mean_atom_alignment_false_positives','mean_mirror_added_false_positives'):
                data[scheme+'_'+key]=q[key]
        crypto.append(data)
    write_csv(output/'costs-aesgcm-by-seed.csv',crypto)
    crypto_summary=[]
    for size,backend in sorted({(r['N'],r['backend']) for r in crypto}):
        cell=[r for r in crypto if r['N']==size and r['backend']==backend]
        assert len(cell)==2
        out={'N':size,'A':cell[0]['A'],'backend':backend,'independent_seeds':2}
        for scheme in ('real_only','phantomrange'):
            for key in ('mean_local_pipeline_ns','mean_distinct_fetches','mean_exact_matches','mean_atom_alignment_false_positives','mean_mirror_added_false_positives'):
                values=[r[scheme+'_'+key] for r in cell]
                out[scheme+'_'+key+'_mean_of_two_seed_means']=sum(values)/2
                out[scheme+'_'+key+'_min_seed_mean']=min(values)
                out[scheme+'_'+key+'_max_seed_mean']=max(values)
        out['pipeline_ratio_of_seed_means']=out['phantomrange_mean_local_pipeline_ns_mean_of_two_seed_means']/out['real_only_mean_local_pipeline_ns_mean_of_two_seed_means']
        out['fetch_ratio_of_seed_means']=out['phantomrange_mean_distinct_fetches_mean_of_two_seed_means']/out['real_only_mean_distinct_fetches_mean_of_two_seed_means']
        crypto_summary.append(out)
    write_csv(output/'costs-aesgcm-summary.csv',crypto_summary)
    for name,data in [('setup-observations.csv',jobs_out),('costs-query-seed-means.csv',query_out),('costs-memory.csv',memory)]:write_csv(output/name,data)
    crypto_pairs=[]
    for size,rep,mode in sorted({(j['N'],j['replicate_id'],j['measurement']) for j in jobs_out if j['cohort']=='aesgcm'}):
        pair=[j for j in jobs_out if j['cohort']=='aesgcm' and (j['N'],j['replicate_id'],j['measurement'])==(size,rep,mode)]
        assert {j['backend'] for j in pair}=={'records','encrypted'}
        for key in ('dataset_sha256','workload_sha256','mirror_sha256','histogram'):
            assert pair[0][key]==pair[1][key],(size,rep,mode,key)
        crypto_pairs.append({'N':size,'replicate_id':rep,'measurement':mode,'matching_dataset_workload_mirror_histogram':True})
    (output/'costs-summary.json').write_text(json.dumps({'sources':source,'validation':findings,'query_rows_independently_checked':query_checks,
        'small_instance_pointer_recalculations':small_pointer_checks,'aesgcm_cross_backend_paired_checks':crypto_pairs,'case_summaries':aggregates,
        'scope':'No new benchmarks or sampling. Logical/serialized metrics independently recalculated; ciphertext bytes checked against the documented actual AES-GCM serialization. Primary summaries use completed timing seeds; all planned observations retained. Cohorts and instruments never pooled; RSS process identity unverified.'},indent=2)+'\n')
    print(json.dumps({'queries_checked':query_checks,'small_pointer_checks':small_pointer_checks,'cohorts':findings},indent=2))

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--evidence-root',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    a=p.parse_args();analyze(a.evidence_root.resolve(),a.output.resolve())
