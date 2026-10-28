"""Analysis-ready summaries and deterministic experiment materialization."""
import csv, hashlib, itertools, json, math, random
from datetime import datetime
from pathlib import Path


MEASUREMENT_PHASES = {"dl_measurement", "ul_measurement"}


def active_config_snapshot(config, direction):
    """Return the controls actually applied during one directional traffic phase."""
    if direction not in ("dl", "ul"):
        raise ValueError(f"Unknown traffic direction: {direction}")
    channel = config["channel"]
    return {
        "schema_version": 1,
        "source": "effective_runner_config",
        "scenario": {"ue_count": config["scenario"]["ue_count"]},
        "mcs": dict(config["mcs"]),
        "harq": dict(config["harq"]),
        "scheduler": dict(config["scheduler"]),
        "link_adaptation": dict(config["link_adaptation"]),
        "radio": {"scs_khz": config["radio"]["scs_khz"],
                  "bandwidth_rb": config["radio"]["bandwidth_rb"],
                  "tdd": dict(config["radio"]["tdd"])},
        # ``seed`` is deliberately omitted: this OAI RFsim path does not
        # consume it. The remaining values are passed to the renderer.
        "channel": {key: channel[key] for key in ("model", "snr_db", "noise_power_db",
                                                     "path_loss_db", "forget_factor", "offset",
                                                     "delay_spread_ns")},
        "traffic": {"active_direction": direction,
                    "offered_rate_mbps": config["traffic"][direction]["offered_rate_mbps"],
                    "per_ue_offered_rate_mbps": config["traffic"][direction]["per_ue_offered_rate_mbps"],
                    "packet_size_bytes": config["traffic"][direction]["packet_size_bytes"]},
    }

def _nums(records, key):
    out=[]
    for r in records:
        value=r
        for part in key.split('.'):
            value=value.get(part) if isinstance(value, dict) else None
        if isinstance(value, (int,float)) and math.isfinite(value): out.append(float(value))
    return out

def statistics(values):
    if not values: return {k: None for k in ('count','mean','std','min','max','median','p05','p25','p75','p95')}
    values=sorted(values); n=len(values)
    def pct(p):
        x=(n-1)*p; lo=int(x); hi=min(lo+1,n-1); return values[lo]+(values[hi]-values[lo])*(x-lo)
    mean=sum(values)/n
    return {'count': n, 'mean': mean, 'std': math.sqrt(sum((x-mean)**2 for x in values)/n),
            'min': values[0], 'max': values[-1], 'median': pct(.5), 'p05': pct(.05), 'p25': pct(.25), 'p75': pct(.75), 'p95': pct(.95)}

def summarize_trial(directory):
    directory=Path(directory); manifest=json.loads((directory/'manifest.json').read_text())
    result=json.loads((directory/'result.json').read_text()) if (directory/'result.json').exists() else {}
    source = directory / 'ue-kpis.jsonl'
    if not source.exists():
        source = directory / 'kpis.jsonl'
    records=[json.loads(x) for x in source.read_text().splitlines()] if source.exists() else []
    records=[r for r in records if r.get('phase','').endswith('_measurement') and r.get('complete')]
    values={}
    sinr_path = 'radio_measurements.ssb_sinr_db' if records and records[0].get('schema_version') == 2 else 'sinr_db'
    for name,path in [('dl_mcs','dl.mcs'),('ul_mcs','ul.mcs'),('dl_bler','dl.bler'),('ul_bler','ul.bler'),
                      ('sinr',sinr_path),('mac_goodput_dl','mac_goodput_mbps.dl'),
                      ('mac_goodput_ul','mac_goodput_mbps.ul')]:
        values[name]=statistics(_nums(records,path))
    cell_source = directory / 'cell-kpis.jsonl'
    cell_records = [json.loads(x) for x in cell_source.read_text().splitlines()] if cell_source.exists() else []
    cell_records = [r for r in cell_records if r.get('phase','').endswith('_measurement')]
    for name,path in [('cell_active_ues','scheduler.active_ues'),
                      ('cell_dl_prb_utilization','scheduler.dl_prb_utilization'),
                      ('cell_ul_prb_utilization','scheduler.ul_prb_utilization'),
                      ('cell_goodput_dl','aggregate_goodput_mbps.dl'),
                      ('cell_goodput_ul','aggregate_goodput_mbps.ul')]:
        values[name]=statistics(_nums(cell_records,path))
    summary={'trial_id':manifest.get('trial_id'), 'status':result.get('status','unknown'),
             'inputs': {k:manifest.get('config',{}).get(k,{}) for k in ('link_adaptation','harq','scheduler','radio','mimo','power_control','channel','traffic','scenario')},
             'runtime_verified':result.get('runtime_config',{}), 'measurement': {'duration_seconds': manifest.get('config',{}).get('traffic',{}).get('measurement_seconds')},
             'summary_kpis':values}
    (directory/'analysis.json').write_text(json.dumps(summary,indent=2,sort_keys=True)+'\n'); return summary

def _records(path):
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def _timestamp(timestamp):
    if not timestamp:
        return None
    try:
        return datetime.fromisoformat(timestamp.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _time_key(timestamp):
    when = _timestamp(timestamp)
    return None if when is None else round(when, 2)


def _flatten_present(row, prefix, value):
    """Flatten only values observed/materialized in this artifact."""
    if isinstance(value, dict):
        for key, child in value.items():
            _flatten_present(row, f"{prefix}.{key}" if prefix else key, child)
    elif isinstance(value, list):
        for index, child in enumerate(value):
            _flatten_present(row, f"{prefix}.{index}", child)
    elif isinstance(value, (str, int, float, bool)) and value is not None:
        row[prefix] = value


def _event_for(record, events):
    when = _timestamp(record.get("timestamp"))
    if when is None:
        return None
    for event in events:
        if event.get("phase") != record.get("phase"):
            continue
        if event.get("start") <= when < event.get("end"):
            return event
    return None


def _applied_channel_for(record, events):
    """Return the latest controller-confirmed epoch at this observation time.

    This intentionally does not infer a nearest profile point: a missing
    acknowledgement remains absent from the export rather than being reported
    as applied configuration.
    """
    when = _timestamp(record.get("timestamp"))
    if when is None:
        return None
    candidates = [event for event in events
                  if event.get("phase") == record.get("phase")
                  and isinstance(event.get("applied_at"), (int, float))
                  and event["applied_at"] <= when]
    return max(candidates, key=lambda event: event["applied_at"], default=None)


def build_dataset_report(trials, output):
    """Export passed-trial measurement observations and return export metadata."""
    rows, skipped = [], []
    for trial in trials:
        directory = Path(trial)
        try:
            result = json.loads((directory / "result.json").read_text())
        except (OSError, json.JSONDecodeError) as exc:
            skipped.append({"trial": str(directory), "reason": f"result_unavailable: {exc}"})
            continue
        if result.get("status") != "passed":
            skipped.append({"trial": str(directory), "reason": f"trial_status: {result.get('status', 'unknown')}"})
            continue
        events = _records(directory / "config-events.jsonl")
        channel_events = _records(directory / "channel-events.jsonl")
        ue_records = _records(directory / "ue-kpis.jsonl")
        if not events:
            skipped.append({"trial": str(directory), "reason": "config_events_unavailable"})
            continue
        if not ue_records:
            skipped.append({"trial": str(directory), "reason": "ue_kpis_unavailable"})
            continue
        cell_by_cycle = {}
        for cell in _records(directory / "cell-kpis.jsonl"):
            key = (cell.get("phase"), _time_key(cell.get("timestamp")))
            if key[1] is not None:
                cell_by_cycle[key] = cell
        emitted = 0
        for record in ue_records:
            if record.get("phase") not in MEASUREMENT_PHASES or _time_key(record.get("timestamp")) is None:
                continue
            event = _event_for(record, events)
            if event is None:
                continue
            row = {"trial_id": record.get("trial_id"), "trial_status": "passed",
                   "observation.timestamp": record.get("timestamp"),
                   "observation.phase": record.get("phase"),
                   "observation.epoch_id": event.get("epoch_id"),
                   "observation.trial_time_s": record.get("trial_time_s"),
                   "observation.phase_time_s": record.get("phase_time_s"),
                   "observation.cell_id": record.get("cell_id")}
            # Identity and KPIs are intentionally separated for downstream
            # feature selection; unavailable leaves are not flattened.
            _flatten_present(row, "ue", record.get("ue", {}))
            for name in ("radio_measurements", "dl", "ul", "buffer", "mac_goodput_mbps",
                         "availability", "counter_epoch", "counter_reset"):
                _flatten_present(row, f"kpi.{name}", record.get(name))
            # Keep KPM measurements beyond the common schema-v2 leaves available
            # to future selectors without changing the existing column contract.
            if isinstance(record.get("e2"), dict):
                _flatten_present(row, "kpi.e2", record["e2"].get("measurements", {}))
            _flatten_present(row, "config", event.get("config", {}))
            channel_event = _applied_channel_for(record, channel_events)
            if channel_event is not None:
                _flatten_present(row, "config.channel_runtime", {
                    "controller": channel_event.get("controller"),
                    "model": channel_event.get("model"),
                    "requested_phase_time_s": channel_event.get("requested_phase_time_s"),
                    "actual_phase_time_s": channel_event.get("actual_phase_time_s"),
                    "effective": channel_event.get("effective_channel"),
                })
            cycle = (record.get("phase"), _time_key(record.get("timestamp")))
            cell = cell_by_cycle.get(cycle)
            if cell is not None:
                row["cell.observation_timestamp"] = cell.get("timestamp")
                for name in ("scheduler", "aggregate_goodput_mbps", "availability"):
                    _flatten_present(row, f"cell.{name}", cell.get(name))
            rows.append(row)
            emitted += 1
        if not emitted:
            skipped.append({"trial": str(directory), "reason": "no_temporally_matched_measurement_records"})
    keys=sorted({k for r in rows for k in r}); out=Path(output)
    if out.suffix.lower()=='.parquet':
        try:
            import pandas as pd; pd.DataFrame(rows,columns=keys).to_parquet(out,index=False)
        except ImportError as exc: raise RuntimeError('Parquet output requires pandas/pyarrow') from exc
    else:
        with out.open('w',newline='') as f:
            w=csv.DictWriter(f,fieldnames=keys); w.writeheader(); w.writerows(rows)
    return {"rows": rows, "skipped": skipped}


def build_dataset(trials, output):
    """Compatibility wrapper returning exported rows only."""
    return build_dataset_report(trials, output)["rows"]

def materialize_sweep(base, sweep, replicates=1, randomize_order=False, seed=0):
    keys=list(sweep); rows=[]
    for combo in itertools.product(*(sweep[k] for k in keys)):
        for replicate in range(replicates):
            item=json.loads(json.dumps(base))
            for path,value in zip(keys,combo):
                node=item
                bits=path.split('.')
                for bit in bits[:-1]: node=node.setdefault(bit,{})
                node[bits[-1]]=value
            item['_replicate']=replicate; item['_seed']=int.from_bytes(hashlib.sha256(f'{seed}:{combo}:{replicate}'.encode()).digest()[:8],'big')
            rows.append(item)
    if randomize_order: random.Random(seed).shuffle(rows)
    return rows
