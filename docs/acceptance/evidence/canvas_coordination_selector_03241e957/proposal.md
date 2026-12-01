```python
def select_diverse_partner(candidates, contributor_ids, existing_traits, complementary_trait="risk_profile"):
    eligible = [agent for agent in candidates if agent.id not in contributor_ids]
    for agent in eligible:
        if agent.diversity_profile:
            trait_val = agent.diversity_profile.get(complementary_trait)
            if trait_val and trait_val not in existing_traits:
                return agent
    return eligible[0] if eligible else None
```
