import os
import json
import subprocess
import shutil
import tempfile
import uuid
import traceback
import logging
import pathlib
import requests
from decimal import Decimal
from google.cloud import storage 

from common import dbintegeration as new_db
from common.config import Config

cfg = Config()
storage_client = storage.Client()

# =========================
# MAIN HANDLER (CLOUD RUN JOB ENTRY POINT)
# =========================
def render_video(params): 
    video_id = params.get("videoID")
    analysis_id = params.get("analysisId")
    user_id = params.get("userID") 
    return RenderVideoProcessing(video_id, user_id, analysis_id)
    
# =========================
# HELPER FUNCTIONS
# =========================
def setup_logging(project_id, video_id, analysis_id):
    """Setup logging for Cloud Run Job"""
    logging.basicConfig(level=logging.INFO)
    return logging.getLogger(__name__)

def make_dirs(project_id, video_id, analysis_id):
    """Create working directory for analysis"""
    path = os.path.join(str(pathlib.Path(__file__).parent), str(analysis_id))
    if not os.path.exists(str(path)):
        os.mkdir(str(path))
    new_db.InsertLogs(project_id, video_id, "varender", f"AnalysisId: {analysis_id}, making directory", "start")

def remove_dirs(project_id, video_id, analysis_id):
    """Remove working directory after processing"""
    path = os.path.join(str(pathlib.Path(__file__).parent), str(analysis_id))
    if os.path.exists(str(path)):
        shutil.rmtree(str(path))
    new_db.InsertLogs(project_id, video_id, "varender", f"AnalysisId: {analysis_id}, removing directory", "end")

def check_dir_exists(analysis_id):
    """Check if working directory exists"""
    path = os.path.join(str(pathlib.Path(__file__).parent), str(analysis_id))
    return os.path.exists(str(path))

def GCSDownloadVideo(project_id, video_id, analysis_id, url, video_path):
    """Download video from Google Cloud Storage"""
    new_db.InsertLogs(project_id, video_id, "varender",
        f"AnalysisId: {analysis_id}, download video", "start")
    
    # Extract object path from URL
    object_path = url.split(f"{cfg.GCS_BUCKET_NAME}/")[1]
    bucket = storage_client.bucket(cfg.GCS_BUCKET_NAME)
    blob = bucket.blob(object_path)
    
    with blob.open("rb") as blob_stream:
        with open(video_path, "wb") as f:
            for chunk in iter(lambda: blob_stream.read(1024 * 1024 * 8), b""):
                f.write(chunk)
    
    new_db.InsertLogs(project_id, video_id, "varender",
        f"AnalysisId: {analysis_id}, download video", "end")

def GCSFinalRendersUpload(project_id, video_id, analysis_id, file_to_upload, upload_filename, ext):
    """Upload final render to Google Cloud Storage"""
    new_db.InsertLogs(project_id, video_id, "varender",
        f"AnalysisId: {analysis_id}, GCSUpload: {file_to_upload}", "start")
    
    bucket = storage_client.bucket(cfg.GCS_BUCKET_NAME)
    object_name = f"{cfg.GCS_DIRECTORY}/{project_id}/FinalRenders/{upload_filename}.{ext}"
    blob = bucket.blob(object_name)
    
    with open(f"{file_to_upload}.{ext}", "rb") as data:
        blob.upload_from_file(data, content_type=f"video/{ext}")
    
    url = f"https://storage.googleapis.com/{cfg.GCS_BUCKET_NAME}/{object_name}"
    logging.info(url)
    
    new_db.InsertLogs(project_id, video_id, "varender",
        f"AnalysisId: {analysis_id}, GCSUpload: {file_to_upload}", "end")
    return url

def SendNotification(user_id, project_id, analysis_id, notification, status):
    """Send notification via webhook"""
    new_db.InsertLogs(project_id, 0, "varender", f"AnalysisId: {analysis_id}, SendNotification", "start")
    parameters = {
        'userId': user_id,
        'projectId': project_id,
        'analysisId': analysis_id,
        'notification': notification,
        'status': status
    }
    response = requests.get(url=cfg.WebAppUrl + '/Home/ReceiveNotification', params=parameters)
    new_db.InsertLogs(project_id, 0, "varender", f"AnalysisId: {analysis_id}, SendNotification", "end")
    return "success"

def SendEmail(project_id, video_id, exception):
    """Send error email"""
    new_db.InsertLogs(project_id, video_id, "varender", "SendExceptionEmail", "start")
    auth_token = new_db.GetSysteParamValue('AuthToken')
    parameters = {
        'projectid': project_id,
        'exceptionMessage': exception,
        'authToken': auth_token,
        'subject': 'Coach Rendering Exception'
    }
    response = requests.get(url=cfg.ApiUrl + '/Project/SendEmail', params=parameters)
    new_db.InsertLogs(project_id, video_id, "varender", "SendExceptionEmail", "end")
    return "success"

# =========================
# FFMPEG VIDEO PROCESSING FUNCTIONS
# =========================
def RenderVideoProcessing(video_id, user_id, analysis_id):
    """Main video rendering function using FFmpeg"""
    temp_files = []
    project_id = 0
    analysis_title = new_db.GetAnalysisTitleById(analysis_id)
    analysis_title = analysis_title.replace("&", "and")
    
    try:
        new_db.InsertLogs(0, video_id, "varender", "RenderVideoProcess", "start")
        video_urls = new_db.GetProjectVideoUrls(video_id)
        subscription_id = new_db.GetOrganizationSubscription(video_id)
        
        # Extract video metadata
        for urls in video_urls:
            video_url = urls.ClipsRenderedUrl
            voiceover_url = urls.VoiceOverUrl
            project_id = urls.ProjectId
            vidwidth = urls.Width
            vidheight = urls.Height
            video_volume = urls.VideoVolume
            voiceover_volume = urls.VoiceOverVolume
            music_volume = urls.MusicVolume
            original_url = urls.Url
            fps = urls.Fps
        
        analysis = new_db.GetAnalysisById(analysis_id)
        for analyse in analysis:
            video_url = analyse.ClipsRenderedUrl
            voiceover_url = analyse.VoiceOverUrl
            video_volume = analyse.VideoVolume
            voiceover_volume = analyse.VoiceOverVolume
            music_volume = analyse.MusicVolume
        
         
        project = new_db.GetProjectById(project_id)
        for p in project:
            team_id = p.TeamId
            organization_id = p.OrganizationID
            project_name = p.ProjectName
        
        project_name = project_name.replace("&", "and")
        
        remove_dirs(project_id, 0, analysis_id)
        make_dirs(project_id, 0, analysis_id)
        
        file_path = os.path.join(str(pathlib.Path(__file__).parent), str(analysis_id))
        clip_render_video = str(file_path) + f"/clip_render_video_{analysis_id}.mp4"
        clip_render_audio = str(file_path) + f"/clip_render_audio_{analysis_id}.mp3"
        
        # Download video from GCS
        GCSDownloadVideo(project_id, video_id, analysis_id, video_url, clip_render_video)
        
        if os.path.exists(clip_render_video):
            new_db.InsertLogs(project_id, video_id, "varender", 
                f"AnalysisId: {analysis_id}, clip rendered video exist locally: {clip_render_video}", "info")
        
        # Get video properties using ffprobe
        try:
            videoclipprobe = json.loads(subprocess.check_output([
                'ffprobe', '-v', 'quiet', '-print_format', 'json', '-show_streams', clip_render_video
            ]).decode())
            
            videoclip_info = next(s for s in videoclipprobe['streams'] if s['codec_type'] == 'video')
            videoclipfps = int(eval(videoclip_info['r_frame_rate']))
            videoclipwidth = int(videoclip_info['width'])
            videoclipheight = int(videoclip_info['height'])
            videoclipduration = float(videoclip_info['duration'])
            
            audioprobe = json.loads(subprocess.check_output([
                'ffprobe', '-v', 'quiet', '-print_format', 'json', '-select_streams', 'a', clip_render_video
            ]).decode())
        except Exception as e:
            new_db.InsertLogs(project_id, video_id, "varender", 
                f"AnalysisId: {analysis_id}, FFmpeg probe failed: {str(e)}", "error")
            raise
        
        temp_files.append(clip_render_video)
        final_rendering_video = clip_render_video
        
        # Extract audio from video
        new_db.InsertLogs(project_id, video_id, "varender", 
            f"AnalysisId: {analysis_id}, extracting audio of main video", "start")
        
        subprocess.run(["ffmpeg", "-i", clip_render_video, clip_render_audio],
                      capture_output=True, check=True)
        
        silence_url = "https://storage.googleapis.com/sportsmarts-storeage/silence.mp3"
        
        if not os.path.exists(clip_render_audio):
            new_db.InsertLogs(project_id, 0, "varender", 
                f"AnalysisId: {analysis_id}, clipRenderAudio not exists, adding silence", "info")
            subprocess.run(["ffmpeg", "-ss", "0", "-t", str(videoclipduration), "-i", silence_url,
                          "-c", "copy", clip_render_audio], capture_output=True, check=True)
        
        temp_files.append(clip_render_audio)
        
        # Convert to mono
        clip_render_audio_mono = str(file_path) + f"/clip_render_audio_{analysis_id}_mono.mp3"
        subprocess.run(["ffmpeg", "-i", clip_render_audio, "-acodec", "mp3", "-ac", "1", 
                       "-ar", "44100", clip_render_audio_mono], capture_output=True, check=True)
        temp_files.append(clip_render_audio_mono)
        
        # Apply video volume
        clip_render_audio_volume = str(file_path) + f"/clip_render_audio_{analysis_id}_mono_volume.mp3"
        volume_value = video_volume if video_volume is not None and video_volume >= 0 else 0.8
        subprocess.run(["ffmpeg", "-i", clip_render_audio_mono, "-filter:a", f"volume={volume_value}",
                       clip_render_audio_volume], capture_output=True, check=True)
        temp_files.append(clip_render_audio_volume)
        
        # Handle music
        new_db.InsertLogs(project_id, video_id, "varender", 
            f"AnalysisId: {analysis_id}, Adding music", "info")
        
        audio_after_adding_music = clip_render_audio_volume
        project_music = new_db.GetAnalysisMusic(analysis_id)
        
        if len(project_music) > 0:
            silenceUrl = "https://storage.googleapis.com/sportsmarts-storeage/silence.mp3"
            music_ffmpeg_command = ["ffmpeg"]
            
            for pm in project_music:
                music_with_silence = []
                
                # Add silence before music
                if pm.VideoStartTime > 0:
                    audio_ss = str(file_path) + f"/audio_ss_{pm.ID}.mp3"
                    subprocess.run(["ffmpeg", "-ss", "0", "-t", str(pm.VideoStartTime), "-i", silenceUrl,
                                  "-c", "copy", audio_ss], capture_output=True, check=True)
                    
                    audio_ss_mono = str(file_path) + f"/audio_ss_{pm.ID}_mono.mp3"
                    subprocess.run(["ffmpeg", "-i", audio_ss, "-acodec", "mp3", "-ac", "1",
                                   "-ar", "44100", audio_ss_mono], capture_output=True, check=True)
                    music_with_silence.append(f"file '{audio_ss_mono}'")
                    temp_files.extend([audio_ss, audio_ss_mono])
                
                # Process music segment
                audio_mono = str(file_path) + f"/audio_{pm.ID}_mono.mp3"
                subprocess.run(["ffmpeg", "-i", pm.Url, "-acodec", "mp3", "-ac", "1",
                               "-ar", "44100", audio_mono], capture_output=True, check=True)
                
                music_duration = pm.EndTime - pm.StartTime
                audio_clip = str(file_path) + f"/audio_{pm.ID}.mp3"
                subprocess.run(["ffmpeg", "-ss", str(pm.StartTime), "-t", str(music_duration), "-i", audio_mono,
                              "-c", "copy", audio_clip], capture_output=True, check=True)
                
                music_with_silence.append(f"file '{audio_clip}'")
                temp_files.extend([audio_mono, audio_clip])
                
                # Add silence after music if needed
                remaining = float(videoclipduration) - float(pm.VideoStartTime + music_duration)
                if remaining > 0:
                    audio_se = str(file_path) + f"/audio_se_{pm.ID}.mp3"
                    subprocess.run(["ffmpeg", "-ss", "0", "-t", str(remaining), "-i", silenceUrl,
                                  "-c", "copy", audio_se], capture_output=True, check=True)
                    
                    audio_se_mono = str(file_path) + f"/audio_se_{pm.ID}_mono.mp3"
                    subprocess.run(["ffmpeg", "-i", audio_se, "-acodec", "mp3", "-ac", "1",
                                   "-ar", "44100", audio_se_mono], capture_output=True, check=True)
                    music_with_silence.append(f"file '{audio_se_mono}'")
                    temp_files.extend([audio_se, audio_se_mono])
                
                # Concatenate music tracks
                concat_file = str(file_path) + f'/musicinputUrls_{pm.ID}.txt'
                with open(concat_file, 'w') as f:
                    for line in music_with_silence:
                        f.write(line + '\n')
                
                output_music = str(file_path) + f"/musicWithSilence_{pm.ID}.mp3"
                subprocess.run(['ffmpeg', '-f', 'concat', '-safe', '0', '-i', concat_file,
                              '-c', 'copy', output_music], capture_output=True, check=True)
                
                music_ffmpeg_command.extend(["-i", output_music])
                temp_files.extend([concat_file, output_music])
            
            # Mix all music tracks
            music_ffmpeg_command.extend(["-filter_complex", 
                f"amix=inputs={len(project_music)}:duration=longest:dropout_transition=0",
                str(file_path) + f"/musicaudio_{analysis_id}.mp3"])
            subprocess.run(music_ffmpeg_command, capture_output=True, check=True)
            
            # Apply music volume
            music_volume_file = str(file_path) + f"/musicaudio_{analysis_id}_volume.mp3"
            if music_volume is not None and music_volume >= 0:
                subprocess.run(["ffmpeg", "-i", str(file_path) + f"/musicaudio_{analysis_id}.mp3",
                              "-filter:a", f"volume={music_volume}", music_volume_file], 
                              capture_output=True, check=True)
                temp_files.append(music_volume_file)
                
                # Merge with video audio
                if audioprobe.get('streams'):
                    audio_final = str(file_path) + f"/audioAfterAddingMusic_{analysis_id}.mp3"
                    subprocess.run(["ffmpeg", "-i", music_volume_file, "-i", clip_render_audio_volume,
                                  "-filter_complex", "amerge", "-c:a", "libmp3lame", "-q:a", "4", audio_final],
                                  capture_output=True, check=True)
                    audio_after_adding_music = audio_final
                    temp_files.append(audio_final)
        
        # Get intro/outro/logo settings
        project_intro_outro_logo = new_db.GetAnalysisIntroOutroLogo(analysis_id)
        
        # Default logo and outro for coach subscription
        if subscription_id == 1:
            logo = "https://storage.googleapis.com/sportsmarts-storeage/RugbyLogo.jpeg"
            logo_position_first = "right"
            logo_position_second = "top"
            logo_width = 200
            logo_height = 59
            outro = "https://storage.googleapis.com/sportsmarts-storeage/Rugby_Outro.mp4"
            intro = ""
        else:
            # Logo logic
            logo = ""
            logo_width = 200
            logo_height = 120
            
            if len(project_intro_outro_logo) > 0 and project_intro_outro_logo[0].LogoUrl:
                for iol in project_intro_outro_logo:
                    if iol.LogoUrl:
                        logo = iol.LogoUrl
                        logo_position_first = iol.LogoPosition.split(' ')[1]
                        logo_position_second = iol.LogoPosition.split(' ')[0]
                        logo_height = iol.LogoHeight
                        logo_width = iol.LogoWidth
            # Add similar logic for team and organization logos
            
            # Intro logic
            intro = ""
            if len(project_intro_outro_logo) > 0 and project_intro_outro_logo[0].IntroUrl:
                intro = project_intro_outro_logo[0].IntroUrl
            
            # Outro logic
            outro = ""
            if len(project_intro_outro_logo) > 0 and project_intro_outro_logo[0].OutroUrl:
                outro = project_intro_outro_logo[0].OutroUrl
        
        # Process annotations
        new_db.InsertLogs(project_id, video_id, "varender", 
            f"AnalysisId: {analysis_id}, RenderVideoProcess, Annotations", "start")
        
        annotations = new_db.GetAnalysisAnnotation(analysis_id) or []
        inputs = [final_rendering_video]
        filter_chains = []
        current_label = "0:v"
        
        for i, ann in enumerate(annotations):
            # Calculate scaled dimensions
            scaled_w = videoclipwidth * (float(ann.Width) / 850.0)
            scaled_h = videoclipheight * (float(ann.Height) / 540.0)
            pos_x = videoclipwidth * (float(ann.Left) / 850.0) - scaled_w / 2
            pos_y = videoclipheight * (float(ann.Top) / 540.0) - scaled_h / 2
            
            # Resize annotation image
            resized_path = os.path.join(file_path, f"ann_{analysis_id}_{ann.ID}.png")
            subprocess.run(["ffmpeg", "-y", "-i", ann.Url, "-vf", f"scale={scaled_w:.1f}:{scaled_h:.1f}",
                          resized_path], capture_output=True, check=True)
            temp_files.append(resized_path)
            inputs.append(resized_path)
            
            overlay_input_idx = len(inputs) - 1
            next_label = f"v{i}"
            filter_chains.append(
                f"[{current_label}][{overlay_input_idx}:v]"
                f"overlay={pos_x:.1f}:{pos_y:.1f}:"
                f"enable='between(t,{ann.StartTime},{ann.EndTime})'"
                f"[{next_label}]"
            )
            current_label = next_label
        new_db.InsertLogs(project_id, video_id, "varender", 
            f"AnalysisId: {analysis_id}, RenderVideoProcess, Annotations", "end")

        new_db.InsertLogs(project_id, video_id, "varender", 
            f"AnalysisId: {analysis_id}, Adding logo", "start")
        # Add logo if exists
        if logo:
            logow = videoclipwidth * (float(logo_width) / 850.0)
            logoh = videoclipheight * (float(logo_height) / 540.0)
            
            # Calculate logo position
            logox = videoclipwidth - logow - 15 if logo_position_first == "right" else 15
            logoy = 15 if logo_position_second == "top" else videoclipheight - logoh - 15
            
            logo_resized = os.path.join(file_path, f"logo_{analysis_id}.png")
            subprocess.run(["ffmpeg", "-y", "-i", logo, "-vf", f"scale={logow:.1f}:{logoh:.1f}",
                          logo_resized], capture_output=True, check=True)
            temp_files.append(logo_resized)
            inputs.append(logo_resized)
            
            filter_chains.append(
                f"[{current_label}][{len(inputs)-1}:v]"
                f"overlay={logox:.1f}:{logoy:.1f}:"
                f"enable='between(t,0,{videoclipduration})'"
                f"[vlogo]"
            )
            current_label = "vlogo"
        new_db.InsertLogs(project_id, video_id, "varender", 
            f"AnalysisId: {analysis_id}, Adding logo", "end")

        new_db.InsertLogs(project_id, video_id, "varender", 
            f"AnalysisId: {analysis_id}, Applying filters", "start")
        # Apply filters if any
        if filter_chains:
            output_video = os.path.join(file_path, f"clip_render_annotated_{analysis_id}.mp4")
            cmd = ["ffmpeg", "-y"]
            for path in inputs:
                cmd.extend(["-i", path])
            cmd.extend([
                "-filter_complex", ";".join(filter_chains),
                "-map", f"[{current_label}]",
                "-map", "0:a?",
                "-pix_fmt", "yuv420p",
                "-c:v", "libx264",
                "-preset", "ultrafast",
                "-crf", "23",
                "-c:a", "aac",
                "-b:a", "192k",
                output_video
            ])
            subprocess.run(cmd, capture_output=True, check=True)
            temp_files.append(output_video)
            final_rendering_video = output_video
        
        new_db.InsertLogs(project_id, video_id, "varender", 
            f"AnalysisId: {analysis_id}, Applying filters", "end")
        # VoiceOver processing (simplified for brevity - maintain the same logic as original)
                # ============================================================
        # PauseResume (FFmpeg only - No MoviePy)
        # ============================================================
        try:

            annotationclipprobe = json.loads(subprocess.check_output([
                'ffprobe',
                '-v', 'quiet',
                '-print_format', 'json',
                '-show_streams',
                final_rendering_video
            ]).decode())

            annotationclip_info = next(
                s for s in annotationclipprobe['streams']
                if s['codec_type'] == 'video'
            )

            annotationclipwidth = int(annotationclip_info['width'])
            annotationclipheight = int(annotationclip_info['height'])
            annotationclipduration = float(annotationclip_info['duration'])

            new_db.InsertLogs(
                project_id,
                video_id,
                "varender",
                f"AnalysisId: {analysis_id}, RenderVideoProcess,final rendering duration before pauseresume, duration: {annotationclipduration}",
                "info"
            )

            new_db.InsertLogs(
                project_id,
                video_id,
                "varender",
                f"AnalysisId: {analysis_id}, RenderVideoProcess,PauseResume work",
                "start"
            )

            pauseresumeclips = []
            pauseresumeaudioclips = []

            pauseresumes = new_db.GetAnalysisVoiceOverPauseResume(analysis_id)

            silence_url = "https://storage.googleapis.com/sportsmarts-storeage/silence.mp3"

            # ========================================================
            # FIRST CLIP
            # ========================================================
            if len(pauseresumes) > 0:

                first_pause_time = float(pauseresumes[0].VideoPauseTime)

                first_audio = str(file_path) + f"/pauseclip_audio_{analysis_id}_1.mp3"
                first_video = str(file_path) + f"/pauseclip_{analysis_id}_1.mp4"

                subprocess.run([
                    "ffmpeg",
                    "-y",
                    "-ss", "0",
                    "-to", str(first_pause_time),
                    "-i", audio_after_adding_music,
                    "-c", "copy",
                    first_audio
                ], capture_output=True, check=True)

                subprocess.run([
                    "ffmpeg",
                    "-y",
                    "-ss", "0",
                    "-to", str(first_pause_time),
                    "-i", final_rendering_video,
                    "-c", "copy",
                    first_video
                ], capture_output=True, check=True)

                temp_files.extend([first_audio, first_video])

                pauseresumeaudioclips.append(
                    f"file 'pauseclip_audio_{analysis_id}_1.mp3'"
                )

                pauseresumeclips.append(
                    f"file 'pauseclip_{analysis_id}_1.mp4'"
                )

            # ========================================================
            # PAUSE LOOP
            # ========================================================
            index = 0

            for pauseresume in pauseresumes:

                # ----------------------------------------------------
                # Create silence audio
                # ----------------------------------------------------
                silence_audio = str(file_path) + f"/pauseclip_audio_{pauseresume.ID}.mp3"

                subprocess.run([
                    "ffmpeg",
                    "-y",
                    "-ss", "0",
                    "-t", str(pauseresume.PauseDuration),
                    "-i", silence_url,
                    "-acodec", "mp3",
                    silence_audio
                ], capture_output=True, check=True)

                silence_audio_mono = str(file_path) + f"/pauseclip_audio_{pauseresume.ID}_mono.mp3"

                subprocess.run([
                    "ffmpeg",
                    "-y",
                    "-i", silence_audio,
                    "-acodec", "mp3",
                    "-ac", "1",
                    "-ar", "44100",
                    silence_audio_mono
                ], capture_output=True, check=True)

                temp_files.extend([
                    silence_audio,
                    silence_audio_mono
                ])

                pauseresumeaudioclips.append(
                    f"file 'pauseclip_audio_{pauseresume.ID}_mono.mp3'"
                )

                # ----------------------------------------------------
                # Extract freeze frame
                # ----------------------------------------------------
                pause_png = str(file_path) + f"/pause_{pauseresume.ID}.png"

                subprocess.run([
                    "ffmpeg",
                    "-y",
                    "-ss", str(pauseresume.VideoPauseTime),
                    "-i", final_rendering_video,
                    "-frames:v", "1",
                    pause_png
                ], capture_output=True, check=True)

                # ----------------------------------------------------
                # Generate pause video
                # ----------------------------------------------------
                pause_video = str(file_path) + f"/pauseclip_{pauseresume.ID}.mp4"

                subprocess.run([
                    "ffmpeg",
                    "-y",
                    "-loop", "1",
                    "-i", pause_png,
                    "-c:v", "libx264",
                    "-t", str(pauseresume.PauseDuration),
                    "-pix_fmt", "yuv420p",
                    "-vf",
                    f"scale={annotationclipwidth}:{annotationclipheight}",
                    pause_video
                ], capture_output=True, check=True)

                temp_files.extend([
                    pause_png,
                    pause_video
                ])

                pauseresumeclips.append(
                    f"file 'pauseclip_{pauseresume.ID}.mp4'"
                )

                # ----------------------------------------------------
                # MIDDLE VIDEO/AUDIO CLIPS
                # ----------------------------------------------------
                if (index + 1) <= (len(pauseresumes) - 1):

                    start_time = float(pauseresume.VideoPauseTime)
                    end_time = float(pauseresumes[index + 1].VideoPauseTime)

                    middle_audio = str(file_path) + f"/pauseclip_audio_{index+2}.mp3"
                    middle_video = str(file_path) + f"/pauseclip_{analysis_id}_{index+2}.mp4"

                    subprocess.run([
                        "ffmpeg",
                        "-y",
                        "-ss", str(start_time),
                        "-to", str(end_time),
                        "-i", audio_after_adding_music,
                        "-c", "copy",
                        middle_audio
                    ], capture_output=True, check=True)

                    subprocess.run([
                        "ffmpeg",
                        "-y",
                        "-ss", str(start_time),
                        "-to", str(end_time),
                        "-i", final_rendering_video,
                        "-c", "copy",
                        middle_video
                    ], capture_output=True, check=True)

                    temp_files.extend([
                        middle_audio,
                        middle_video
                    ])

                    pauseresumeaudioclips.append(
                        f"file 'pauseclip_audio_{index+2}.mp3'"
                    )

                    pauseresumeclips.append(
                        f"file 'pauseclip_{analysis_id}_{index+2}.mp4'"
                    )

                index += 1

            # ========================================================
            # LAST CLIP
            # ========================================================
            if len(pauseresumes) > 0:

                last_pause = pauseresumes[-1]

                last_audio = str(file_path) + f"/pauseclip_audio_{index+2}.mp3"
                last_video = str(file_path) + f"/pauseclip_{analysis_id}_{index+2}.mp4"

                subprocess.run([
                    "ffmpeg",
                    "-y",
                    "-ss", str(float(last_pause.VideoPauseTime)),
                    "-to", str(annotationclipduration),
                    "-i", audio_after_adding_music,
                    "-c", "copy",
                    last_audio
                ], capture_output=True, check=True)

                subprocess.run([
                    "ffmpeg",
                    "-y",
                    "-ss", str(float(last_pause.VideoPauseTime)),
                    "-to", str(annotationclipduration),
                    "-i", final_rendering_video,
                    "-c", "copy",
                    last_video
                ], capture_output=True, check=True)

                temp_files.extend([
                    last_audio,
                    last_video
                ])

                pauseresumeaudioclips.append(
                    f"file 'pauseclip_audio_{index+2}.mp3'"
                )

                pauseresumeclips.append(
                    f"file 'pauseclip_{analysis_id}_{index+2}.mp4'"
                )

                # ====================================================
                # CONCAT VIDEO
                # ====================================================
                concat_video_txt = str(file_path) + f"/pauseresumeinputUrls_{analysis_id}.txt"

                with open(concat_video_txt, 'w') as f:
                    for line in pauseresumeclips:
                        f.write(line + '\n')

                pause_resume_video = str(file_path) + f"/pauseresumeclip_{analysis_id}.mp4"

                subprocess.run([
                    "ffmpeg",
                    "-y",
                    "-f", "concat",
                    "-safe", "0",
                    "-i", concat_video_txt,
                    "-c", "copy",
                    pause_resume_video
                ], capture_output=True, check=True)

                temp_files.extend([
                    concat_video_txt,
                    pause_resume_video
                ])

                final_rendering_video = pause_resume_video

                # ====================================================
                # CONCAT AUDIO
                # ====================================================
                concat_audio_txt = str(file_path) + f"/pauseresumeaudioinputUrls_{analysis_id}.txt"

                with open(concat_audio_txt, 'w') as f:
                    for line in pauseresumeaudioclips:
                        f.write(line + '\n')

                pause_resume_audio = str(file_path) + f"/pauseresumeclip_audio_{analysis_id}.mp3"

                subprocess.run([
                    "ffmpeg",
                    "-y",
                    "-f", "concat",
                    "-safe", "0",
                    "-i", concat_audio_txt,
                    "-c", "copy",
                    pause_resume_audio
                ], capture_output=True, check=True)

                temp_files.extend([
                    concat_audio_txt,
                    pause_resume_audio
                ])

                audio_after_adding_music = pause_resume_audio

            new_db.InsertLogs(
                project_id,
                video_id,
                "varender",
                f"AnalysisId: {analysis_id}, RenderVideoProcess,PauseResume work end",
                "end"
            )

        except Exception as e:

            new_db.InsertLogs(
                project_id,
                video_id,
                "varender",
                f"AnalysisId: {analysis_id}, PauseResume ERROR: {str(e)}",
                "exception"
            )

            raise

        # ============================================================
        # VoiceOver
        # ============================================================
        # ============================================================
        # VoiceOver (FFmpeg only - No MoviePy)
        # ============================================================
        new_db.InsertLogs(
            project_id,
            video_id,
            "varender",
            f"AnalysisId: {analysis_id}, RenderVideoProcess,VoiceOver work start",
            "start"
        )

        if voiceover_url:

            new_db.InsertLogs(
                project_id,
                video_id,
                "varender",
                f"AnalysisId: {analysis_id}, if voice over url exists",
                "info"
            )

            # --------------------------------------------------------
            # Convert voiceover to mono
            # --------------------------------------------------------
            voiceover_mono = str(file_path) + f"/voiceover_{analysis_id}_mono.mp3"

            subprocess.run([
                "ffmpeg",
                "-y",
                "-i", voiceover_url,
                "-acodec", "mp3",
                "-ac", "1",
                "-ar", "44100",
                voiceover_mono
            ], capture_output=True, check=True)

            temp_files.append(voiceover_mono)

            # --------------------------------------------------------
            # Apply voiceover volume
            # --------------------------------------------------------
            final_voice_source = voiceover_mono

            if voiceover_volume is not None and voiceover_volume >= 0:

                voiceover_volume_file = str(file_path) + f"/voiceover_{analysis_id}_mono_volume.mp3"

                subprocess.run([
                    "ffmpeg",
                    "-y",
                    "-i", voiceover_mono,
                    "-filter:a",
                    f"volume={voiceover_volume * 5}",
                    voiceover_volume_file
                ], capture_output=True, check=True)

                temp_files.append(voiceover_volume_file)

                final_voice_source = voiceover_volume_file

            # --------------------------------------------------------
            # Mix main audio + voiceover properly
            # --------------------------------------------------------
            final_voice_audio = str(file_path) + f"/finalrenderingaudiowithvoiceover_{analysis_id}.mp3"

            subprocess.run([
                "ffmpeg",
                "-y",
                "-i", audio_after_adding_music,
                "-i", final_voice_source,
                "-filter_complex",
                "amix=inputs=2:duration=longest:dropout_transition=0",
                "-c:a",
                "libmp3lame",
                "-q:a",
                "2",
                final_voice_audio
            ], capture_output=True, check=True)

            temp_files.append(final_voice_audio)

            # --------------------------------------------------------
            # Attach final mixed audio to video
            # --------------------------------------------------------
            final_video_with_voiceover = str(file_path) + f"/finalRenderingVideoWithVoiceover_{analysis_id}.mp4"

            subprocess.run([
                "ffmpeg",
                "-y",
                "-i", final_rendering_video,
                "-i", final_voice_audio,
                "-map", "0:v:0",
                "-map", "1:a:0",
                "-c:v", "copy",
                "-c:a", "aac",
                "-shortest",
                final_video_with_voiceover
            ], capture_output=True, check=True)

            temp_files.append(final_video_with_voiceover)

            final_rendering_video = final_video_with_voiceover
            audio_after_adding_music = final_voice_audio

        else:

            new_db.InsertLogs(
                project_id,
                video_id,
                "varender",
                f"AnalysisId: {analysis_id}, voice over url not exists",
                "info"
            )

            final_without_voice = str(file_path) + f"/finalRenderingVideoWithoutVoiceover_{analysis_id}.mp4"

            subprocess.run([
                "ffmpeg",
                "-y",
                "-i", final_rendering_video,
                "-i", audio_after_adding_music,
                "-map", "0:v:0",
                "-map", "1:a:0",
                "-c:v", "copy",
                "-c:a", "aac",
                "-shortest",
                final_without_voice
            ], capture_output=True, check=True)

            temp_files.append(final_without_voice)

            final_rendering_video = final_without_voice

        new_db.InsertLogs(
            project_id,
            video_id,
            "varender",
            f"AnalysisId: {analysis_id}, RenderVideoProcess,VoiceOver work end",
            "end"
        )
        
        # Final render and upload
        new_db.InsertLogs(project_id, video_id, "varender", 
            f"AnalysisId: {analysis_id}, final_rendering_video_with_audio", "start")
        final_rendering_video_with_audio = final_rendering_video.rsplit('.', 1)[0] + "-aac.mp4"
        subprocess.run(["ffmpeg", "-i", final_rendering_video, "-acodec", "aac", "-vcodec", "copy",
                       final_rendering_video_with_audio], capture_output=True, check=True)
        new_db.InsertLogs(project_id, video_id, "varender", 
            f"AnalysisId: {analysis_id}, final_rendering_video_with_audio", "end")
        # Generate full size (1920x1080) version
        new_db.InsertLogs(project_id, video_id, "varender", 
            f"AnalysisId: {analysis_id}, fullsize_render_video", "start")
        fullsize_render_video = final_rendering_video_with_audio.rsplit('.', 1)[0] + "-fullsize.mp4"
        subprocess.run([
            "ffmpeg", "-i", final_rendering_video_with_audio,
            "-filter_complex", "scale=1920:1080:force_original_aspect_ratio=decrease,pad=1920:1080:-1:-1,setsar=1,fps=25",
            "-b:v", "6M", "-c:v", "libx264", "-c:a", "aac", "-preset:v", "veryfast",
            fullsize_render_video
        ], capture_output=True, check=True)
        new_db.InsertLogs(project_id, video_id, "varender", 
            f"AnalysisId: {analysis_id}, fullsize_render_video", "end")
        vid_filename = str(uuid.uuid4())
        render_video_url = GCSFinalRendersUpload(project_id, video_id, analysis_id, 
                                                 fullsize_render_video.rsplit('.', 1)[0], 
                                                 vid_filename, "mp4")
        
        # Update database
        new_db.UpdateVideoRenderUrl(project_id, video_id, render_video_url, vid_filename, analysis_id)
        new_db.UpdateAnalysisRenderUrl(analysis_id, render_video_url)
        
        # Send notification
        SendNotification(user_id, project_id, analysis_id, 
                        f"Analysis ({analysis_title}) of project ID {project_id} ({project_name}) is fully rendered.",
                        "success")
        
        # Cleanup
        remove_dirs(project_id, video_id, analysis_id)
        new_db.InsertLogs(0, video_id, "varender", "RenderVideoProcess", "end")
        return "Video Rendered"
        
    except Exception as e:
        error_trace = traceback.format_exc()
        
        if not check_dir_exists(analysis_id):
            new_db.InsertLogs(project_id, video_id, "varender", "Folder not exist", "exception") 
        
        remove_dirs(project_id, video_id, analysis_id)
        new_db.UpdateAnalysisStatus(analysis_id, 3)
        
        try:
            new_db.InsertLogs(project_id, video_id, "varender", 
                            f"AnalysisId: {analysis_id}\nEXCEPTION TRACE:\n{error_trace}", "exception")
        except Exception:
            pass
        
        SendEmail(project_id, video_id, f"Final Render ({project_id}) ERROR\n\n{error_trace}")
        new_db.ErrorLog("RenderVideo", error_trace)
        
        return f"Error: {str(e)}"


     

 