# Completed-child wake loss survives approval replay

Test source119a3bf18 loses only the downstream root wake after child1 commits success. The same public approval replay correctly does not repeat child1, but also never admits original child2. One failed control; original scratch SQL/log/captures retained. No live app provider or model calls. Recovery must invoke only the original authority-checked root continuation after verified successful settlement, preserving child identity and current authority.
