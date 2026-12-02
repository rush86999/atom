from pathlib import Path
import json,xml.etree.ElementTree as E
p=Path(__file__).parent
def counts(name):
 rows=list(E.parse(p/name).iter("testcase"));return len(rows),sum(x.find("failure") is not None for x in rows),sum(x.find("error") is not None for x in rows),sum(x.find("skipped") is not None for x in rows)
assert counts("baseline/junit.xml")== (8,3,0,0)
for v in ["3.11","3.14"]: assert counts("fixed/"+v+"/junit.xml")== (22,0,0,0)
assert counts("ci-registration-negative.xml")== (692,2,0,0)
assert counts("ci-preservation.xml")== (692,0,0,0)
print("Passed original public baseline, dual-version scoped repair and CI-preservation joins; bounded audit read only.")
