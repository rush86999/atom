"""Read-only independent joins of retained test/process evidence; no API or DB."""
from pathlib import Path
import json,re,xml.etree.ElementTree as ET
p=Path(__file__).parent
load=lambda name:json.loads((p/name).read_text())
def cases(name):
 rows=list(ET.parse(p/name).iter('testcase'))
 assert all(x.find('error') is None and x.find('skipped') is None for x in rows)
 return rows
def failures(rows):return {x.get('classname','')+'::'+x.get('name',''):x.find('failure').get('message','') for x in rows if x.find('failure') is not None}
pattern=re.compile(r'^\S+?(::.*?) <- (.*?) (PASSED|FAILED) \[',re.M)
def outcomes(name):return [('backend/tests/'+m.group(2).split('backend/tests/',1)[1]+m.group(1),m.group(3)) for m in pattern.finditer((p/name).read_text())]
assert len(cases('dataset-baseline/junit.xml'))==12 and len(failures(cases('dataset-baseline/junit.xml')))==6
assert len(cases('native-baseline/junit.xml'))==10 and len(failures(cases('native-baseline/junit.xml')))==8
r=load('REGRESSION_VERIFICATION.public.json');assert r['phase']=='staged_for_root_review' and r['source_unchanged'] and r['original_review_prefix_and_remaining_match_all187_311_outcomes']
for v in ['3.11','3.14']:
 assert r['counts'][v]['cases']==345 and r['counts'][v]['passed']==338 and r['counts'][v]['failed']==7 and r['counts'][v]['all_failures_match_selected_original_reader']
 assert len(cases('focused/'+v+'/junit.xml'))==30 and not failures(cases('focused/'+v+'/junit.xml'))
 readers=cases('regression/'+v+'-learning_readers/junit.xml');assert len(readers)==129
 assert failures(readers)==failures(cases('selected-original-baseline/'+v+'/junit.xml')) and len(failures(readers))==7
 native=cases('regression/'+v+'-native_source/junit.xml');assert len(native)==29 and not failures(native)
assert len(cases('regression/3.11-learning_review_routes/junit.xml'))==187 and not failures(cases('regression/3.11-learning_review_routes/junit.xml'))
first=outcomes('regression/3.14-learning_review_routes/partial-before-guard.log');rest=outcomes('regression/3.14-learning_review_routes/remaining.log');full=outcomes('regression/3.11-learning_review_routes/pytest.log')
assert len(first)==173 and len(rest)==14 and full==first+rest and all(result=='PASSED' for _,result in first+rest)
assert len(cases('regression/3.14-learning_review_routes/remaining.xml'))==14 and not failures(cases('regression/3.14-learning_review_routes/remaining.xml'))
assert not (p/'regression/3.14-learning_review_routes/junit.xml').exists()
assert load('ORIGINAL_GUARD_STATUS.public.json')['reason']=='30_minute_test_limit'
a=load('native-process/VERIFICATION.public.json');assert a['phase']=='passed' and a['no_candidate_get'] and a['raw_journal_unchanged']
current=a['current_process'];changed=a['changed_source_process'];assert current['pid']!=changed['pid']
old=current['rows']['own']['ids'];assert len(old)==1 and current['rows']['sibling']['ids']==old and not current['rows']['foreign_workspace']['ids']
assert all(not x['ids'] for x in changed['rows'].values()) and current['journal']==changed['journal']
assert 'DIFFERENT agent' in current['rows']['sibling']['block'] and 'background only' in current['rows']['sibling']['block']
b=load('native-rereview/VERIFICATION.public.json');assert b['phase']=='passed' and b['source_copy_verified'] and b['original_world_unchanged'] and b['old_native_lesson_withheld_before_review'] and b['old_entry_preserved']
fresh=b['fresh_process'];new=fresh['rows']['own']['ids'];assert len(new)==1 and new!=old and fresh['rows']['sibling']['ids']==new and not fresh['rows']['foreign_workspace']['ids']
old_entry=next(x for x in current['journal']['learning']['log'] if x['id']==old[0]);assert next(x for x in fresh['journal']['learning']['log'] if x['id']==old[0])==old_entry
assert load('TEACHING_FLOW_DIAGRAM_PARSE.json')['phase']=='parsed'
print('Passed baseline/focused345case join, exact7failure comparisons, explicit173+14segmentation, process/source-correction/history/provenance checks; no whole-goal claim.')
