"""Read-only acquisition hints for an exact, already analysed Comfy API graph."""
from pathlib import PurePosixPath


def workflow_requirements(report, inventory):
    """Keep availability separate from same-named downloaded/bound candidates.

    Names suggest candidates, never prove model identity or change a graph. The
    operator reviews a file before binding it and explicitly applies its exact
    Comfy name. Live analysis remains the submission authority.
    """
    analysis = report['analysis']
    groups = {}
    candidate_budget = 256
    for requirement in analysis['model_requirements']:
        key = (requirement['category'], requirement['name'])
        if key not in groups:
            name = PurePosixPath(requirement['name']).name
            bound = [row for row in inventory['bindings']
                     if row['present'] and row['category'] == key[0]
                     and PurePosixPath(row['name']).name == name]
            downloads = [row for row in inventory['available']
                         if PurePosixPath(row['source']['filename']).name == name]
            shown_bound = bound[:min(8, candidate_budget)]
            candidate_budget -= len(shown_bound)
            shown_downloads = downloads[:min(8, candidate_budget)]
            candidate_budget -= len(shown_downloads)
            groups[key] = {
                'category': key[0], 'name': key[1],
                'availability': requirement['availability'],
                'matched_names': requirement['matched_names'], 'references': [],
                'bound_candidates': shown_bound, 'download_candidates': shown_downloads,
                'candidate_count': len(bound) + len(downloads),
                'search_query': PurePosixPath(name).stem[:256],
            }
        groups[key]['references'].append({key: requirement[key]
                                         for key in ('node_id', 'input_name', 'class_type')})
    missing = set(analysis['missing_node_types'])
    return {
        'schema_version': 1, 'workflow_sha256': analysis['workflow_sha256'],
        'instance': report['instance'], 'execution_ready': report['execution_ready'],
        'live_error': report['live_error'],
        'nodes': [{'class_type': name, 'availability':
                   ('missing' if name in missing else 'available')
                   if analysis['live_catalog_used'] else 'unverified'}
                  for name in analysis['class_types']],
        'models': list(groups.values()),
        'unclassified_weight_inputs': analysis['unclassified_weight_inputs'],
        'blockers': analysis['blockers'], 'warnings': analysis['warnings'],
        'inventory_available': inventory.get('available_for_review', True),
        'inventory_has_more': inventory['has_more'],
        'effects': {'downloads': False, 'bindings_changed': False,
                    'workflow_changed': False, 'loads_weights': False},
    }
