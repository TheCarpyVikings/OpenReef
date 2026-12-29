# Logging a maintenance job, and taking it back

Two services log and undo the jobs on the Maintenance page. Neither moves any
equipment.

## Log a job

`openreef.record_task_completion` logs a task as done. Ask for a response to
learn what was logged:

```yaml
- action: openreef.record_task_completion
  data:
    task_id: water_change
    volume: 20
    volume_unit: L
  response_variable: job
```

| Answer | Meaning |
|---|---|
| `entry_id` | The entry's own id. Keep it if you may want to take the job back |
| `label` | The job's name |
| `timestamp` | When it was done |
| `litres_from_batch` | Litres taken from the mixing batch, or 0 |

## Take it back

```yaml
- action: openreef.take_back_task_completion
  data:
    entry_id: "{{ job.entry_id }}"
  response_variable: undone
```

| Answer | Meaning |
|---|---|
| `entry_id`, `label`, `timestamp` | The job |
| `taken_back` | `true` the first time, `false` if it was already taken back |
| `litres_returned` | Litres put back in the mix vessel |
| `message` | The same in a sentence |

A second call for the same job changes nothing and answers with only `entry_id`,
`taken_back`, `litres_returned` and `message`. An id that OpenReef doesn't know is
an error, and so is a job that OpenReef logged itself.

Delete and Undo on the Maintenance page do the same thing.

## When the litres stay out

OpenReef keeps with each job what it really drew, and from which batch. The
litres go back only while that batch is still in the vessel. They stay out, and
the answer and the activity log say why, when:

- the batch was used up or closed
- the vessel was topped up, or its level was corrected by hand
- the vessel has no room for them
- the job was logged before version 0.7.246. Nothing was kept for it, so the
  answer doesn't mention water. Correct the level on the Mixing page if needed.
