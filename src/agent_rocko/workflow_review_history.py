"""Small, reference-only repair history for newly versioned workflow contexts."""
import re


def prior_output_reference(workload_id, receipt):
    """Project recorded identity, never an inferred round or effect attestation."""
    if (type(receipt) is not dict or receipt.get('workload_id') != workload_id
            or receipt.get('role') != 'worker'
            or any(type(receipt.get(key)) is not str
                   or re.fullmatch(r'[A-Za-z0-9._:/-]{1,192}', receipt[key]) is None
                   for key in ('operation_id', 'workload_id', 'capsule_id'))
            or type(receipt.get('attempt')) is not int or receipt['attempt'] < 1):
        raise ValueError('invalid prior worker output identity')
    artifact = receipt.get('artifact')
    if (type(artifact) is not dict or type(artifact.get('sha256')) is not str
            or re.fullmatch(r'[0-9a-f]{64}', artifact['sha256']) is None):
        raise ValueError('invalid prior worker artifact identity')
    return dict(workload_id=workload_id, source_operation_id=receipt['operation_id'],
                capsule_id=receipt['capsule_id'], attempt=receipt['attempt'],
                artifact_sha256=artifact['sha256'])


def verify_prior_outputs(fabric, context, owner_capsule_id):
    """Check exact host receipts once per source operation, without reading bodies."""
    observed = {}
    for workload_id, receipt in context['prior_outputs'].items():
        ref = prior_output_reference(workload_id, receipt)
        operation_id = ref['source_operation_id']
        if operation_id not in observed:
            observed[operation_id] = fabric.operation(operation_id)
        source = observed[operation_id]
        operation = source['operation']
        if operation['owner_capsule_id'] != owner_capsule_id:
            raise ValueError('prior worker output belongs to another owner')
        workload = next((row for row in operation['workloads']
                         if row['workload_id'] == workload_id), None)
        if (source['outputs'].get(workload_id) != receipt or workload is None
                or workload['state'] != 'completed' or workload['attempt'] != receipt['attempt']):
            raise ValueError('prior worker output differs from its recorded completed attempt')
    return observed
