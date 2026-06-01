import pyodbc
import logging
from datetime import datetime

from common import config

cfg = config.Config()


# =====================================================
# INTERNAL DB CONNECTION
# =====================================================
def get_connection():
    return pyodbc.connect(
        'DRIVER={ODBC Driver 17 for SQL Server};'
        f'SERVER={cfg.DBCONNSERV};'
        f'DATABASE={cfg.DBASE};'
        f'UID={cfg.DBBUUID};'
        f'PWD={cfg.DBPW}'
    )


# =====================================================
# SYSTEM PARAMS
# =====================================================
def GetSysteParamValue(value):
    try:
        cnxn = get_connection()
        cursor = cnxn.cursor()

        query = f"SELECT ParamValue FROM SysParams WHERE ParamName='{value}'"
        cursor.execute(query)

        row = cursor.fetchone()

        cnxn.close()

        return row[0] if row else None

    except Exception as e:
        logging.exception(e)
        return None


# =====================================================
# LOGGING
# =====================================================
def InsertLogs(ProjectID, VideoID, ServiceName, Description, Status):
    try:
        cnxn = get_connection()
        cursor = cnxn.cursor()

        query = """
        INSERT INTO tbl_Logs (ProjectID, VideoID, ServiceName, Description, Status)
        VALUES (?, ?, ?, ?, ?)
        """

        cursor.execute(query, ProjectID, VideoID, ServiceName, Description, Status)

        cnxn.commit()
        cnxn.close()

    except Exception as e:
        logging.exception(e)


# =====================================================
# PROJECT VIDEO
# =====================================================
def GetProjectVideoUrls(videoID):
    try:
        cnxn = get_connection()
        cursor = cnxn.cursor()

        sql = """
        SELECT Url,VoiceOverUrl,ProjectId,ClipsRenderedUrl,Width,Height,Fps,VideoVolume,VoiceOverVolume,MusicVolume
        FROM ProjectVideos
        WHERE ID = ?
        """

        cursor.execute(sql, videoID)
        results = cursor.fetchall()

        cnxn.close()
        return results

    except Exception as e:
        logging.exception(e)
        return []


def GetProjectVideoAnnotation(videoID):
    try:
        cnxn = get_connection()
        cursor = cnxn.cursor()

        sql = """
        SELECT Type,StartTime,EndTime,Text,Fill,FontFamily,FontSize,
               Height,[Left],Opacity,TextBackgroundColor,[Top],Width,
               Url,Angle,CanvasHeight,CanvasWidth,RenderTop,RenderLeft
        FROM ProjectVideoAnnotations
        WHERE VideoID = ?
        """

        cursor.execute(sql, videoID)
        results = cursor.fetchall()

        cnxn.close()
        return results

    except Exception as e:
        logging.exception(e)
        return []


# =====================================================
# UPDATE VIDEO
# =====================================================
def UpdateVideoThumbnailUrl(videoID, thumbnailUrl):
    try:
        cnxn = get_connection()
        cursor = cnxn.cursor()

        cursor.execute(
            "UPDATE ProjectVideos SET ThumbnailUrl=? WHERE ID=?",
            thumbnailUrl, videoID
        )

        cnxn.commit()
        cnxn.close()

    except Exception as e:
        logging.exception(e)


def UpdateVideoChanges(projectID, videoID, width, height, duration, fps):
    try:
        cnxn = get_connection()
        cursor = cnxn.cursor()

        sql = """
        UPDATE ProjectVideos
        SET Width=?, Height=?, Duration=?, Fps=?
        WHERE ID=?
        """

        cursor.execute(sql, width, height, duration, fps, videoID)

        cnxn.commit()
        cnxn.close()

        InsertLogs(
            projectID,
            videoID,
            "video_update",
            "Video metadata updated",
            "info"
        )

    except Exception as e:
        logging.exception(e)


# =====================================================
# LIBRARY VIDEO
# =====================================================
def GetLibraryVideo(videoID):
    try:
        cnxn = get_connection()
        cursor = cnxn.cursor()

        cursor.execute("""
        SELECT Name, VideoUrl, ID
        FROM LibraryVideo
        WHERE ID = ?
        """, videoID)

        results = cursor.fetchall()
        cnxn.close()

        return results

    except Exception as e:
        logging.exception(e)
        return []


def UpdateLibraryVideoThumbnailUrl(videoID, thumbnailUrl):
    try:
        cnxn = get_connection()
        cursor = cnxn.cursor()

        cursor.execute("""
        UPDATE LibraryVideo
        SET ThumbnailUrl=?
        WHERE ID=?
        """, thumbnailUrl, videoID)

        cnxn.commit()
        cnxn.close()

    except Exception as e:
        logging.exception(e)


# =====================================================
# ERROR LOG
# =====================================================
def ErrorLog(serviceName, error):
    try:
        cnxn = get_connection()
        cursor = cnxn.cursor()

        cursor.execute("""
        INSERT INTO ErrorLog (Date, ServiceName, Error)
        VALUES (?, ?, ?)
        """, datetime.now(), serviceName, str(error))

        cnxn.commit()
        cnxn.close()

    except Exception as e:
        logging.exception(e)

def UpdateVideoPreviewUrl(videoID,previewVideoUrl):
    try:
        cnxn = get_connection()
        cursor = cnxn.cursor()
        sql='''update ProjectVideos set PreviewUrl='{0}' where ID='{1}' '''.format(previewVideoUrl,videoID)
    
        data = cursor.execute(sql)
        cnxn.commit()
        cnxn.close()
        del cnxn
    except Exception as e: 
        logging.info(e)

def GetClipByID(clipID):
    try:
        cnxn = get_connection()
        cursor = cnxn.cursor()
        sql='''  select ID,StartTime,EndTime,Interval,Url,Duration from ProjectVideoClips WHERE ID ='{}' '''.format(clipID)

    
        data = cursor.execute(sql)
        
        results = cursor.fetchall()
        cnxn.close()
        del cnxn
        logging.info(results)
        return results
    except Exception as e: 
        logging.info(e)

def UpdateClipUrl(clipID,url,duration):
    try:
        cnxn = get_connection()
        cursor = cnxn.cursor()
        sql='''update ProjectVideoClips set Url='{1}', ActualClipDuration='{2}' where ID='{0}' '''.format(clipID,url,duration)
        logging.info("sql "+str(sql))
        data = cursor.execute(sql)
        cnxn.commit()
        cnxn.close()
        del cnxn
    except Exception as e: 
        logging.info(e)

def UpdateVideoRenderingStatus(videoID):
    try:
        cnxn = get_connection()
        cursor = cnxn.cursor()
        sql='''update ProjectVideos set IsRendering=0,IsClipRendering=0 where ID='{0}' '''.format(videoID)
    
        data = cursor.execute(sql)
        cnxn.commit()
        cnxn.close()
        del cnxn
    except Exception as e: 
        logging.info(e)

def GetProjectPrimaryVideo(projectID):
    try:
        cnxn = get_connection()
        cursor = cnxn.cursor()
        sql=''' select ID,Url,IsClipRendering,Width,Height,Fps,IsMerging from ProjectVideos where ProjectId='{}' and (IsImportFromLibrary is null or IsImportFromLibrary=0) and CameraAngle='1' '''.format(projectID)

    
        data = cursor.execute(sql)
        
        results = cursor.fetchall()
        cnxn.close()
        del cnxn
        logging.info(results)
        return results
    except Exception as e: 
        logging.info(e)

def GetAnalysisById(analysisId):
    try:
        cnxn = get_connection()
        cursor = cnxn.cursor()
        sql='''  select VoiceOverUrl,ClipsRenderedUrl,VideoVolume,VoiceOverVolume,MusicVolume from ProjectAnalysis WHERE ID ='{}' '''.format(analysisId)
    
        data = cursor.execute(sql)
        
        results = cursor.fetchall()
        cnxn.close()
        del cnxn
        return results
    except Exception as e: 
        logging.info(e)

def GetProjectById(projectID):
    try:
        cnxn = get_connection()
        cursor = cnxn.cursor()
        sql='''  select ISNULL(ProjectName,'Game') as ProjectName, TeamId,OrganizationID from projects WHERE ID ='{}' '''.format(projectID)
    
        data = cursor.execute(sql)
        
        results = cursor.fetchall()
        cnxn.close()
        del cnxn
        return results
    except Exception as e: 
        logging.info(e)   

def GetProjectVideoCount(projectId):
    try:
        cnxn = get_connection()

        cursor = cnxn.cursor()

        sql = """
            SELECT COUNT(ID) 
            FROM ProjectVideos 
            WHERE ProjectId = ?
        """

        cursor.execute(sql, projectId)
        row = cursor.fetchone()

        cnxn.close()

        return row[0] if row else 0

    except Exception as e:
        logging.exception("GetProjectVideoCount failed")
        return 0

def GetAnalysisClips(analysisID):
    try:
        cnxn = get_connection()
        cursor = cnxn.cursor()
        sql='''  select pvc.ID,StartTime,EndTime,VideoID,pvc.Url,pv.Width,pv.Height,pv.IsImportFromLibrary from ProjectVideoClips pvc inner join ProjectVideos pv on pv.id=pvc.VideoID WHERE pvc.AnalysisId ='{}'  and (IsDelete is null or IsDelete=0)  order by SortOrder '''.format(analysisID)

    
        data = cursor.execute(sql)
        
        results = cursor.fetchall()
        cnxn.close()
        del cnxn
        logging.info(results)
        return results
    except Exception as e: 
        logging.info(e)

def UpdateAnalysisRenderClipUrl(projectID,analysisId,renderVideoUrl,thumbnailUploadUrl):
    try:
        cnxn = get_connection()
        cursor = cnxn.cursor()
      
        sql='''update ProjectAnalysis set ClipsRenderedUrl='{0}',ClipRenderedThumbnailUrl='{2}',Status=2 where ID='{1}' '''.format(renderVideoUrl,analysisId,thumbnailUploadUrl)
        cursor.execute(sql)    
        sql='''update Projects set Status=6 where ID='{0}' '''.format(projectID)
        cursor.execute(sql)             
        cnxn.commit()
        cnxn.close()
        del cnxn
    except Exception as e: 
        logging.info(e)

def UpdateAnalysisStatus(analysisId,status):
    try:
        cnxn = get_connection()
        cursor = cnxn.cursor()
        sql='''update ProjectAnalysis set Status='{0}'  where ID='{1}' '''.format(status,analysisId)
    
        data = cursor.execute(sql)
        cnxn.commit()
        cnxn.close()
        del cnxn
    except Exception as e: 
        logging.info(e)


def GetMergingVideos(projectId,cameraAngle):
    conn = get_connection()
    cursor = conn.cursor()

    query = '''select Url,ID,Name from ProjectVideos where ProjectId={0} and CameraAngle={1} and IsMerging=1 '''.format(projectId,cameraAngle)
    
    cursor.execute(query)                
    mergeVideos = cursor.fetchall()
    conn.close()
    del conn
    
    return mergeVideos

def AddMergeVideo(projectId,url,name,cameraAngle):
    try:
        cnxn = get_connection()
        cursor = cnxn.cursor()
        query = '''insert into ProjectVideos(ProjectId,Url,Name,PreviewUrl,CameraAngle) values ('{0}','{1}','{2}','{3}','{4}')'''.format(projectId,url,name,url,cameraAngle)
        cursor.execute(query)
        cnxn.commit()
        insertedVideoId = cursor.execute('SELECT @@IDENTITY AS id;').fetchone()[0]
        cnxn.close()
        del cnxn
        return insertedVideoId
    except Exception as e: 
        logging.info(e)
        return 0

def UpdatePrimaryVideoMergingUrl(videoId, url, name):
    try:
        cnxn = get_connection()
        cursor = cnxn.cursor()
        sql='''update projectvideos set Url='{0}', Name='{1}' where ID='{2}' '''.format(url,name,videoId)
        cursor.execute(sql)             
        cnxn.commit()
        cnxn.close()
        del cnxn
    except Exception as e: 
        logging.info(e)       


def GetProjectPrimaryVideoForMerge(projectID,camerAngle):
    try:
        cnxn = get_connection()
        cursor = cnxn.cursor()
        sql=''' select ID,Url,IsClipRendering,Width,Height,Fps,IsMerging from ProjectVideos where ProjectId='{0}' and CameraAngle={1} and (IsImportFromLibrary is null or IsImportFromLibrary=0) '''.format(projectID,camerAngle)

    
        data = cursor.execute(sql)
        
        results = cursor.fetchall()
        cnxn.close()
        del cnxn
        logging.info(results)
        return results
    except Exception as e: 
        logging.info(e)



def GetAnalysisTitleById(analysisId):
    try:
        cnxn = get_connection()
        cursor = cnxn.cursor()
        sql='''  select  ISNULL(eg.groupname,'General') as Title from ProjectAnalysis pa left join EventGroups eg on pa.EventGroupId=eg.Id where pa.ID={} '''.format(analysisId)

    
        data = cursor.execute(sql)
        
        results = cursor.fetchall()
        analysisTitle="General"
        for row in results:
            analysisTitle=row[0]
        cnxn.close()
        del cnxn 
        return analysisTitle
    except Exception as e: 
        logging.info(e)


def GetProjectNameById(projectId):
    try:
        cnxn = get_connection()
        cursor = cnxn.cursor()
        sql='''  select ISNULL(ProjectName,'Game') as ProjectName from projects WHERE ID ='{}' '''.format(projectId)

    
        data = cursor.execute(sql)
        
        results = cursor.fetchall()
        projectName=""
        for row in results:
            projectName=row[0]
        cnxn.close()
        del cnxn 
        return projectName
    except Exception as e: 
        logging.info(e)
    
def GetOrganizationSubscription(videoId):    
    try:
        cnxn = get_connection()
        cursor = cnxn.cursor()
        sql='''  select o.SubscriptionId from ProjectVideos pv inner join projects p on p.Id =pv.ProjectId inner join Organizations o on o.Id = p.OrganizationID  where pv.ID ='{}' '''.format(videoId)
        
        cursor.execute(sql)
        for row in cursor:
            subscriptionId = row[0]
          
        return subscriptionId   
    except Exception as e: 
        logging.info(e)  

def GetAnalysisMusic(analysisId):
    try:
        cnxn = get_connection()
        cursor = cnxn.cursor()
        sql='''  select * from ProjectMusic where AnalysisId='{}' '''.format(analysisId)
    
        data = cursor.execute(sql)
        
        results = cursor.fetchall()
        cnxn.close()
        del cnxn
        return results
    except Exception as e: 
        print(e)              
           
def GetAnalysisIntroOutroLogo(analysisId):
    try:
        cnxn = get_connection()
        
        cursor = cnxn.cursor()
        sql='''  select IntroUrl,OutroUrl,LogoUrl,LogoPosition,LogoHeight,LogoWidth from IntroOutroLogo where AnalysisId='{}' '''.format(analysisId)
        
        data = cursor.execute(sql)
        
        results = cursor.fetchall()
        cnxn.close()
        del cnxn
        return results
    except Exception as e:    
        logging.info(e)    

def GetAnalysisAnnotation(analysisId):
    try:
        cnxn = get_connection()
        cursor = cnxn.cursor()
        sql='''  select ID,Type,StartTime,EndTime,Text,Fill,FontFamily,FontSize,Height,[Left],Opacity,TextBackgroundColor,[Top],Width,Url,Angle,
        CanvasHeight, CanvasWidth, RenderTop,RenderLeft from ProjectVideoAnnotations WHERE AnalysisId ='{}'  order by [Order] '''.format(analysisId)
    
        data = cursor.execute(sql)
    
        results = cursor.fetchall()
        cnxn.close()
        del cnxn
        #logging.info(results)
        return results
    except Exception as e: 
        logging.info(e)  

def UpdateVideoRenderUrl(projectID,videoID,renderVideoUrl,renderVideoName, analysisId):
    try:
        cnxn = get_connection()
        cursor = cnxn.cursor()
        sql='''update ProjectVideos set RenderedVideoUrl='{0}',IsRendering=0,StatusCode=7 where ID='{1}' '''.format(renderVideoUrl,videoID)
    
        data = cursor.execute(sql)
        sql='''update Projects set Status=7 where ID='{0}' '''.format(projectID)
    
        data = cursor.execute(sql)

        query = '''INSERT INTO ProjectVideoFinalRenders (VideoId, Url, Name,AnalysisId) Values ('{0}','{1}','{2}','{3}') '''.format(videoID,renderVideoUrl,renderVideoName,analysisId)
        cursor.execute(query)
        cnxn.commit()
        cnxn.close()
        del cnxn
    except Exception as e: 
        logging.info(e)


def UpdateAnalysisRenderUrl(analysisId,renderVideoUrl):
    try:
        cnxn = get_connection()
        cursor = cnxn.cursor()
        sql='''update ProjectAnalysis set RenderedVideoUrl='{0}',Status=5 where ID='{1}' '''.format(renderVideoUrl,analysisId)
    
        data = cursor.execute(sql)
       
        cnxn.commit()
        cnxn.close()
        del cnxn
    except Exception as e: 
        logging.info(e)    

def GetAnalysisVoiceOverPauseResume(analysisId):
    try:
        cnxn = get_connection()
        cursor = cnxn.cursor()
        sql=''' select ID,VideoPauseTime,PauseDuration from ProjectVideovoiceoverpauseResume where AnalysisId='{}' '''.format(analysisId)
    
        data = cursor.execute(sql)
    
        results = cursor.fetchall()
        cnxn.close()
        del cnxn
        return results
    except Exception as e: 
        logging.info(e)