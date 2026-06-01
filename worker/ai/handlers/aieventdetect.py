import os
import json
import time
import logging
import pathlib
import shutil
import subprocess 
import pandas as pd
import pyodbc
import boto3
import requests 
import numpy as np
from collections import Counter
from scipy import signal
import math

from datetime import date, datetime, timedelta
from scipy.io import wavfile
from pydub import AudioSegment

from common import dbintegeration as db
from common.config import Config 

cfg = Config()

aws_region= db.GetSystemParamValue('AWSRegion')
aws_access_key_id= db.GetSystemParamValue('AWSAccessKeyId')
aws_secret_access_key= db.GetSystemParamValue('AWSSecretAccessKey')
rekognition_client = boto3.client(
    'rekognition',
       region_name=aws_region,
    aws_access_key_id=aws_access_key_id,
    aws_secret_access_key=aws_secret_access_key
)

projectArn = db.GetSystemParamValue('AWSProjectArn')
projectVersionArn = db.GetSystemParamValue('AWSProjectVersionArn')


# =========================
# MAIN PIPELINE
# =========================
def process_ai_event_detect(params):

    video_id = params.get("videoId")
    project_id = params.get("projectId")
    domain_id = params.get("domainId")

    base_path = pathlib.Path("/tmp") / str(video_id)
    frames_path = base_path / "frames"
    audio_path = base_path / "audio.wav"

    try:
        db.UpdateProjectStatus(project_id,4)
        db.InsertLogs(project_id,domain_id,"vaeventdetectnuig","Project Status Change","AI Processing")
        fps = db.GetSystemParamValue('Fps')
        frames_path.mkdir(parents=True, exist_ok=True)

        video_url = db.GetVideoUrlById(video_id)

        db.InsertLogs(project_id, video_id, "vaeventdetectnuig",
                      "extract frames ffmpeg subprocess", "start")

        subprocess.run([
            "ffmpeg",
            "-i", video_url,
            "-vf", f"fps={fps}",
            str(frames_path / "frame_%04d.jpg")
        ], check=True, timeout=600)

        db.InsertLogs(project_id, video_id, "vaeventdetectnuig",
                      "extract frames ffmpeg subprocess", "end")

        db.InsertLogs(project_id, video_id, "vaeventdetectnuig",
                      "extract audio ffmpeg subprocess", "start")

        subprocess.run([
            "ffmpeg",
            "-i", video_url,
            "-vn",
            "-acodec", "pcm_s16le",
            "-ar", "16000",
            "-ac", "1",
            str(audio_path)
        ], check=True, timeout=600)

        db.InsertLogs(project_id, video_id, "vaeventdetectnuig",
                      "extract audio ffmpeg subprocess", "end")

        # =========================
        # CONFIG (FULL FIXED)
        # =========================
        config = {
            "input": {
                "video_path": str(base_path / "video"),
                "audio_path": str(audio_path)
            },

            "output": {
                "events_path": str(base_path / "events.csv"),
                "customvision_print_path": str(base_path / "predictions.csv"),
                "predictions_path": str(base_path / "all_predictions.csv"),
                "events_new_logic_path": str(base_path / "eventsNewLogic.csv"),
                "events_time_path": str(base_path / "events_time.csv")
            },

            "event_detection": {
                "fps": int(fps),
                "confidence_threshold": 0.5,
                "pattern_window_length": 20,
                "pattern_window_stride": 10,
                "pattern_event_time_frame": 5,
                "pattern_window_class_pred_min": 0.8
            },

            "whistle_detection": {
        'frequency_start' : 1850, #1700
        'frequency_end' : 2350, #2400
        'smoothing_windowlength' : 5,
        'smoothing_polyorder' : 3,
        'signal_detect_percentage' : 0.75,#0.5
        'signal_search_window' : 7,
        'interval_min_len' : 1.0
    }

        }

        # =========================
        # INFERENCE
        # =========================
        predictions = run_boto3_inference(
            project_id,
            video_id,
            list(frames_path.glob("*.jpg"))
        )

        audio_duration = get_audio_duration(audio_path)

        whistle_times = find_whistles(
            project_id, video_id, audio_path, config["whistle_detection"], audio_duration
        )

        # =========================
        # STEP 1: split
        # =========================
        preds = [p["prediction"] for p in predictions]
        confs = [p["confidence"] for p in predictions]

        labels = [
            "Conversion",
            "Goal Line Dropout",
            "Half Time",
            "Lineout",
            "Maul",
            "Negative",
            "Restart-22",
            "Restart-Half-Way",
            "Ruck",
            "Scrum"
        ]

        # =========================
        # STEP 2: minimum confidence
        # =========================
        new_labels, new_preds = minimum_confidence(
            project_id,
            video_id,
            preds,
            confs,
            labels,
            config['event_detection']['confidence_threshold']
        )

        # =========================
        # STEP 3: patterns
        # =========================
        events = find_patterns(
            project_id,
            video_id,
            config['event_detection'],
            new_preds,
            new_labels 
        )

        # =========================
        # STEP 4: write CSV
        # =========================
        print_all(
            project_id,
            video_id,
            events,
            whistle_times,
            config['output']['events_path'] 
        )

        # DB + extra logic
        extend_events_list(project_id, video_id, config)

        custom_predictions = PrintCustomVisionPredictions(
            video_id, project_id, config["output"]["customvision_print_path"]
        )

        db.load_data_into_db_new_logic(
            project_id, video_id, domain_id, config, custom_predictions
        )
        db.DeleteImageLoopLogs(project_id)
        db.UpdateProjectStatus(project_id,5)
        db.InsertLogs(project_id, video_id,"vaeventdetectnuig","Project Status","AI Coding Complete")
        return "success"

    except Exception as e:
        db.DeleteImageLoopLogs(project_id)
        db.UpdateProjectStatus(project_id,10)
        logging.exception("AI pipeline failed")
        return "error"

    finally:
        if base_path.exists():
            shutil.rmtree(base_path, ignore_errors=True)


# =========================
# INFERENCE (FIXED)
# =========================
def run_boto3_inference(project_id, video_id, frame_paths):
    db.InsertLogs(project_id, video_id,"vaeventdetectnuig","run_boto3_inference","start")  
    results = []
    db.UpdateProjectVideoAIProcessing(video_id, 1)
    class_labels = [
        "Conversion",
        "Goal Line Dropout",
        "Half Time",
        "Lineout",
        "Maul",
        "Negative",
        "Restart-22",
        "Restart-Half-Way",
        "Ruck",
        "Scrum"
    ]

    class_labels = [c.lower() for c in class_labels]
    label_map = {name: i for i, name in enumerate(class_labels)}

    start_rekognition_model_if_required(project_id, video_id)

    for frame_path in sorted(frame_paths):
        db.InsertLogs(project_id, video_id,"vaeventdetectnuig",f"predict frame_path: {frame_path}","info")  
        frame = frame_path.name.split('_')[-1].split('.')[0] 
        try:
            with open(frame_path, "rb") as img:
                response = rekognition_client.detect_custom_labels(
                    Image={'Bytes': img.read()},
                    ProjectVersionArn=projectVersionArn
                )
        except Exception as e:
            db.InsertLogs(project_id, video_id, "vaeventdetectnuig",
                          f"frame_path: {frame_path}, rekognition error: {e}", "error")
            continue

        labels = response.get("CustomLabels", [])

        if labels:
            top = labels[0]
            tag_name = top["Name"]
            confidence = top["Confidence"] / 100

            tag = tag_name.lower()
            prediction = label_map.get(tag, label_map.get("negative", 0))

        else:
            tag_name = "Negative"
            confidence = 0
            prediction = 0

        results.append({
            "frame": frame,
            "tag_name": tag_name,
            "confidence": confidence,
            "prediction": prediction
        })

        db.InsertClassificationImageProcessing(
            project_id, video_id, prediction, confidence, int(frame), tag_name
        )
    db.UpdateProjectVideoAIProcessing(video_id, 0)
    stop_rekognition_if_idle(project_id, video_id)
    db.InsertLogs(project_id, video_id,"vaeventdetectnuig","run_boto3_inference","end")  
    return results

def start_rekognition_model_if_required(project_id, video_id):

    response = rekognition_client.describe_project_versions(
        ProjectArn=projectArn
    )

    status = response['ProjectVersionDescriptions'][0]['Status']

    db.InsertLogs(project_id, video_id, "vaeventdetectnuig", f"rekognition_model_status: {status}", "info")

    if status != "RUNNING":
        rekognition_client.start_project_version(
            ProjectVersionArn=projectVersionArn,
            MinInferenceUnits=1
        )

    for _ in range(120):
        response = rekognition_client.describe_project_versions(
            ProjectArn=projectArn
        )
        status = response['ProjectVersionDescriptions'][0]['Status']

        if status == "RUNNING":
            break

        time.sleep(5)


def stop_rekognition_if_idle(project_id, video_id):
    db.InsertLogs(project_id, video_id,"vaeventdetectnuig","stopping aws rekognize model","start")  
    
    ai_processing = db.GetAIProcessingVideos()
    db.InsertLogs(project_id, video_id,"vaeventdetectnuig",f"ai_processing videos: {len(ai_processing)}","info")  
    
    if len(ai_processing) == 0:
        rekognition_client.stop_project_version(
            ProjectVersionArn=projectVersionArn
        )
    db.InsertLogs(project_id, video_id,"vaeventdetectnuig","stopping aws rekognize model","end")  
# =========================
# HELPERS (UNCHANGED LOGIC)
# =========================
def get_audio_duration(audio_path):
    audio = AudioSegment.from_wav(audio_path)
    return len(audio) / 1000


def find_whistles(projectId, videoId, audio_path, config, audio_duration):

    temp_files = []
    pairs = []
    db.InsertLogs(projectId, videoId,"vaeventdetectnuig","find whistle","start") 
    try:
        # CASE 1: large audio → split
        if audio_duration > 900:

            orgAudio = AudioSegment.from_wav(str(audio_path))
            chunks = int(np.ceil(audio_duration / 900))

            for i in range(chunks):

                t1 = (900 * i) * 1000
                t2 = min((900 * (i + 1)), audio_duration) * 1000

                chunk_audio = orgAudio[t1:t2]

                tmp_file = f"/tmp/tmp_audio_{projectId}_{i}.wav"
                chunk_audio.export(tmp_file, format="wav")

                temp_files.append(tmp_file)

                samplerate, wavdata = wavfile.read(tmp_file)

                if wavdata.size > 0:
                    pairs.extend(
                        GetWhistleTimePairs(
                            projectId,
                            videoId,
                            wavdata,
                            samplerate,
                            config,
                            i
                        )
                    )

        # CASE 2: small audio
        else:
            samplerate, wavdata = wavfile.read(audio_path)

            if wavdata.size > 0:
                pairs = GetWhistleTimePairs(
                    projectId,
                    videoId,
                    wavdata,
                    samplerate,
                    config,
                    0
                )

    except Exception as e: 
        return []

    finally:
        for f in temp_files:
            if os.path.exists(f):
                os.remove(f)

    db.InsertLogs(projectId, videoId,"vaeventdetectnuig",f"find whistle pairs: {len(pairs)}","info") 
    db.InsertLogs(projectId, videoId,"vaeventdetectnuig","find whistle","end") 
    return pairs
 
def GetWhistleTimePairs(projectId, videoId, wavdata, samplerate, config, iteration):
    db.InsertLogs(projectId, videoId,"vaeventdetectnuig","GetWhistleTimePairs","start") 
    freqs_total, time_total, specto_data = signal.spectrogram(
        wavdata,
        samplerate
    )

    smoothed = signal.savgol_filter(
        specto_data,
        config['smoothing_windowlength'],
        config['smoothing_polyorder']
    )

    # reduce frequency range
    freq_idx_start, freq_idx_end = reduce_to_freqs(
        projectId,
        videoId,
        config['frequency_start'],
        config['frequency_end'],
        freqs_total
    )

    selection = smoothed[freq_idx_start:freq_idx_end, :]

    threshold = np.max(selection) - (
        np.max(selection) * config['signal_detect_percentage']
    )

    starts, ends = find_signals(
        projectId,
        videoId,
        config,
        selection,
        threshold
    )

    start_times = time_total[starts]
    end_times = time_total[ends]
    db.InsertLogs(projectId, videoId,"vaeventdetectnuig","GetWhistleTimePairs","end") 
    return combine_times(
        projectId,
        videoId,
        start_times,
        end_times,
        config['interval_min_len'],
        iteration
    )

def combine_times(projectId, videoId, start_times, end_times, interval_min_len, iteration):
    db.InsertLogs(projectId, videoId,"vaeventdetectnuig","combine_times","start") 
    if len(start_times) == 0 or len(end_times) == 0:
        db.InsertLogs(projectId, videoId,"vaeventdetectnuig","combine_times","end") 
        return []

    pairs = []

    current_start = start_times[0] + (900 * iteration)
    current_end = end_times[0] + (900 * iteration)

    for i in range(1, len(start_times)):

        start = start_times[i] + (900 * iteration)
        end = end_times[i] + (900 * iteration)

        if (start - current_end) < interval_min_len:
            current_end = end
        else:
            pairs.append([current_start, current_end])
            current_start, current_end = start, end

    pairs.append([current_start, current_end])
    db.InsertLogs(projectId, videoId,"vaeventdetectnuig",f"pairs len: {len(pairs)}","info") 
    db.InsertLogs(projectId, videoId,"vaeventdetectnuig","combine_times","end") 
    return np.array(pairs)

def reduce_to_freqs(projectId, videoId, start, end, all_freqs):
    db.InsertLogs(projectId, videoId,"vaeventdetectnuig","reduce_to_freqs","start") 
    if start is None or end is None:
        return 0, len(all_freqs)

    if start < 0 or end < 0 or start > end:
        return 0, len(all_freqs)

    idx_start = 0
    idx_end = len(all_freqs)

    for i in range(len(all_freqs)):

        if all_freqs[i] < start:
            idx_start = i + 1

        if all_freqs[i] > end:
            idx_end = i
            break
    db.InsertLogs(projectId, videoId,"vaeventdetectnuig","reduce_to_freqs","end")         
    return idx_start, idx_end

def find_signals(projectId, videoId, config, data, minimum):
    db.InsertLogs(projectId, videoId,"vaeventdetectnuig","find_signals","start")  
    window = config['signal_search_window']
    left_pad = window // 2
    right_pad = window - left_pad

    starts = []
    ends = []

    if data.size == 0 or data.shape[1] < window:
        return np.array([]), np.array([])

    previous_found = False

    for i in range(left_pad, data.shape[1] - right_pad):

        segment = data[:, i - left_pad:i + right_pad]
        signal_found = np.any(segment > minimum)

        if signal_found != previous_found:
            previous_found = signal_found

            if signal_found:
                starts.append(i)
            else:
                ends.append(i)
    db.InsertLogs(projectId, videoId,"vaeventdetectnuig","find_signals","end")  
    return np.array(starts), np.array(ends)


def extend_events_list(projectId, videoId, config):
    db.InsertLogs(projectId, videoId, "vaeventdetectnuig",
                          "extend events list ", "start")
    path = config['output']['events_path']

    if not os.path.exists(path):
        return []

    events_csv = pd.read_csv(path)

    events_grp = []
    whistles = []

    ftr = [3600, 60, 1]

    for _, row in events_csv.iterrows():

        try:
            event_class = row['class']
            st = row['starttime']
            et = row['endtime']

            st_sec = np.ceil(
                sum(a * b for a, b in zip(ftr, map(float, st.split(':'))))
            )
            et_sec = np.ceil(
                sum(a * b for a, b in zip(ftr, map(float, et.split(':'))))
            )

            if event_class == 'whistle':
                whistles.append(('whistle', st_sec, et_sec))
            elif event_class != 'GenFootage':
                events_grp.append((event_class, st_sec, et_sec))

        except Exception as e:
            db.InsertLogs(projectId, videoId, "vaeventdetectnuig",
                          f"extend_events_list error: {e}", "error")
    db.InsertLogs(projectId, videoId, "vaeventdetectnuig",
                          f"extend events events_grp: {len(events_grp)}, whistles: {len(whistles)}", "info")                      
    db.InsertLogs(projectId, videoId, "vaeventdetectnuig",
                          "extend events list ", "end")
    return events_grp + whistles

 
def PrintCustomVisionPredictions(videoId, projectId, predictionpath):
    db.InsertLogs(projectId, videoId, "vaeventdetectnuig",
                          "PrintCustomVisionPredictions", "start")
    predictionAndConfidence = db.GetProjectVideoPredictionsConfidences(videoId, projectId)

    custom_predictions = []

    for item in predictionAndConfidence: 
        custom_predictions.append({
            "frame": item.Frame,
            "prediction": item.Predictions,
            "confidence": item.Confidence,
            "tag_name": item.TagName
        })

    db.InsertLogs(projectId, videoId, "vaeventdetectnuig",
                          f"custom_predictions length: {len(custom_predictions)}", "info")
    db.InsertLogs(projectId, videoId, "vaeventdetectnuig",
                          "PrintCustomVisionPredictions", "end")
    return custom_predictions


def minimum_confidence(projectId, videoId, preds, confs, labels, threshold):
    new_labels = labels.copy()
    new_label_idx = len(new_labels)

    new_labels.append("Uncertain")

    db.InsertLogs(projectId, videoId,
                  "vaeventdetectnuig",
                  "minimum_confidence start",
                  "info")

    for i in range(len(preds)):
        if confs[i] < threshold:
            preds[i] = new_label_idx
    db.InsertLogs(projectId, videoId,
                  "vaeventdetectnuig",
                  "minimum_confidence end",
                  "info")
    return new_labels, preds


def find_patterns(projectId, videoId, config, preds, labels):
    db.InsertLogs(projectId, videoId,
                  "vaeventdetectnuig",
                  "find patterns",
                  "start")
    window_size = config['pattern_window_length']
    stride = config['pattern_window_stride']

    acc_preds = accumulate_preds(preds, window_size, len(labels), stride)

    class_pred_minimum = math.floor(
        window_size * config['pattern_window_class_pred_min']
    )

    final_preds = []

    for i in range(acc_preds.shape[0]):
        max_class = np.argmax(acc_preds[i, :])

        if acc_preds[i, max_class] >= class_pred_minimum:
            final_preds.append(labels[max_class])
        else:
            final_preds.append('None')

    event_frame_window = config['pattern_event_time_frame'] * config['fps'] / stride

    events = group_predictions(projectId, videoId, final_preds, event_frame_window)

    # convert to time format (UNCHANGED LOGIC)
    if len(events) > 0:
        for e in events:
            e[1] = str(timedelta(seconds=(e[1] * stride) / config['fps']))
            e[2] = str(timedelta(seconds=(e[2] * stride) / config['fps']))

    db.InsertLogs(projectId, videoId,
                  "vaeventdetectnuig",
                  f"find patterns events: {len(events)}",
                  "info")        
    db.InsertLogs(projectId, videoId,
                  "vaeventdetectnuig",
                  "find patterns",
                  "end")
    return events


def print_all(projectId, videoId, events, whistle_times, path):

    db.InsertLogs(projectId, videoId,
                  "vaeventdetectnuig",
                  f"print all events: {len(events)}",
                  "info")
    db.InsertLogs(projectId, videoId,
                  "vaeventdetectnuig",
                  f"print all whistles: {len(whistle_times)}",
                  "info")
    os.makedirs(os.path.dirname(path), exist_ok=True)

    with open(path, 'w+', encoding='utf-8') as out_file:
        out_file.write('class,starttime,endtime\n')

        # EVENTS
        for e in events:
            if e[0] != "Uncertain":
                out_file.write(f"{e[0]},{e[1]},{e[2]}\n")

        # WHISTLES
        for w in whistle_times:
            try:
                db.InsertLogs(projectId, videoId,
                  "vaeventdetectnuig",
                  f"print all whistles each length: {len(w)}",
                  "info")
                # robust handling
                if len(w) >= 2:
                    out_file.write(
                        f"whistle,"
                        f"{str(timedelta(seconds=float(w[0])))}," 
                        f"{str(timedelta(seconds=float(w[1])))}\n"
                    )
            except Exception as e:
                db.InsertLogs(projectId, videoId,
                  "vaeventdetectnuig",
                  f"print all whistles each ex: {e}",
                  "exception")
                logging.error(f"WHISTLE WRITE ERROR: {e}")
                logging.error(f"VALUE: {w}")
                continue

def accumulate_preds(preds, window_size, num_classes, stride=1):

    number_windows = max(
        1,
        math.floor((len(preds) - window_size) / stride) + 1
    )

    accumulated = np.zeros((number_windows, num_classes), dtype=int)

    for i in range(number_windows):
        idx = i * stride
        window = preds[idx: min(idx + window_size, len(preds))]

        counts = Counter(window)

        for k, v in counts.items():
            if 0 <= k < num_classes:
                accumulated[i, k] = v

    return accumulated


# =========================================================
# FIXED: group_predictions
# =========================================================
def group_predictions(projectId, videoId, preds, event_frame_window):

    db.InsertLogs(projectId, videoId,
                  "vaeventdetectnuig",
                  "group predictions start",
                  "info")

    if len(preds) == 0:
        return []

    events = []

    start_idx = 0
    while start_idx < len(preds) and preds[start_idx] == 'None':
        start_idx += 1

    if start_idx == len(preds):
        return []

    current = [preds[start_idx], start_idx, start_idx]
    prev = preds[start_idx]

    for i in range(start_idx + 1, len(preds)):

        if preds[i] != prev:

            if prev != 'None':
                current[2] = i
                events.append(current)

            if preds[i] != 'None':
                current = [preds[i], i, i]

            prev = preds[i]

    if prev != 'None':
        current[2] = len(preds) - 1
        events.append(current)

    events = [e for e in events if e[0] != 'Uncertain']

    merged = []

    if events:
        cur = events[0]

        for i in range(1, len(events)):

            if (
                events[i][0] == cur[0]
                and (events[i][1] - cur[2]) <= event_frame_window
            ):
                cur[2] = events[i][2]
            else:
                merged.append(cur)
                cur = events[i]

        merged.append(cur)

    return merged
