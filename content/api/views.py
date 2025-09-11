import os
import logging
from rest_framework.views import APIView
from rest_framework.parsers import MultiPartParser, FormParser
from rest_framework.response import Response
from rest_framework.renderers import BaseRenderer
from rest_framework import status
from rest_framework.permissions import IsAuthenticated, IsAdminUser
from django.http import Http404, FileResponse
from django.conf import settings

from .serializers import VideoUploadSerializer, VideoListSerializer
from ..models import Video
from .utils import convert_video_to_hls, generate_thumbnail

logger = logging.getLogger(__name__)


class M3U8Renderer(BaseRenderer):
    media_type = 'application/vnd.apple.mpegurl'
    format = 'm3u8'
    charset = None
    render_style = 'binary'

    def render(self, data, accepted_media_type=None, renderer_context=None):
        return data


class TSRenderer(BaseRenderer):
    media_type = 'video/MP2T'
    format = 'ts'
    charset = None
    render_style = 'binary'

    def render(self, data, accepted_media_type=None, renderer_context=None):
        return data


def process_video(video):
    """Verarbeitet das hochgeladene Video: HLS + Thumbnail."""
    input_path = video.original_file.path
    basename, _ = os.path.splitext(os.path.basename(video.original_file.name))

    hls_base = os.path.join(settings.MEDIA_ROOT, "videos/hls")
    thumb_dir = os.path.join(settings.MEDIA_ROOT, "videos/thumbnails")

    # HLS-Konvertierung
    manifest_480p = convert_video_to_hls(input_path, os.path.join(hls_base, f"480p/{basename}"), 480)
    manifest_720p = convert_video_to_hls(input_path, os.path.join(hls_base, f"720p/{basename}"), 720)
    manifest_1080p = convert_video_to_hls(input_path, os.path.join(hls_base, f"1080p/{basename}"), 1080)

    # Thumbnail-Erstellung
    thumbnail_path = os.path.join(thumb_dir, f"{basename}.jpg")
    generate_thumbnail(input_path, thumbnail_path)

    # Pfade setzen (relativ zu MEDIA_ROOT)
    video.hls_480p_manifest = os.path.relpath(manifest_480p, settings.MEDIA_ROOT)
    video.hls_720p_manifest = os.path.relpath(manifest_720p, settings.MEDIA_ROOT)
    video.hls_1080p_manifest = os.path.relpath(manifest_1080p, settings.MEDIA_ROOT)
    video.thumbnail = os.path.relpath(thumbnail_path, settings.MEDIA_ROOT)
    video.save()


class VideoUploadView(APIView):
    permission_classes = [IsAdminUser]
    authentication_classes = []
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request):
        serializer = VideoUploadSerializer(data=request.data)
        if serializer.is_valid():
            video = serializer.save()
            try:
                process_video(video)
                return Response(
                    {"detail": "Video uploaded and processed successfully."},
                    status=status.HTTP_201_CREATED,
                )
            except Exception as e:
                logger.error(f"Error processing video {video.id}: {e}", exc_info=True)
                return Response(
                    {"error": "Upload succeeded, but processing failed.", "detail": str(e)},
                    status=status.HTTP_500_INTERNAL_SERVER_ERROR,
                )
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class VideoListView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        try:
            videos = Video.objects.all().order_by('-upload_date')
            serializer = VideoListSerializer(videos, many=True, context={"request": request})
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error in VideoListView: {e}", exc_info=True)
            return Response(
                {"error": "Unable to fetch videos", "detail": str(e)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )


class HLSManifestView(APIView):
    renderer_classes = [M3U8Renderer]
    permission_classes = [IsAuthenticated]

    def get(self, request, movie_id, resolution):
        try:
            video = Video.objects.get(pk=movie_id)
        except Video.DoesNotExist:
            raise Http404("Video not found.")

        media_root = settings.MEDIA_ROOT
        basename, _ = os.path.splitext(os.path.basename(video.original_file.name))
        hls_dir = os.path.join(media_root, f'videos/hls/{resolution}/{basename}')
        manifest_path = os.path.join(hls_dir, "index.m3u8")

        if not os.path.isfile(manifest_path):
            raise Http404("HLS manifest not found.")

        return FileResponse(open(manifest_path, "rb"), content_type="application/vnd.apple.mpegurl")


class HLSSegmentView(APIView):
    renderer_classes = [TSRenderer]
    permission_classes = [IsAuthenticated]

    def get(self, request, movie_id, resolution, segment):
        try:
            video = Video.objects.get(pk=movie_id)
        except Video.DoesNotExist:
            raise Http404("Video not found.")

        media_root = settings.MEDIA_ROOT
        basename, _ = os.path.splitext(os.path.basename(video.original_file.name))
        hls_dir = os.path.join(media_root, f'videos/hls/{resolution}/{basename}')
        segment_path = os.path.join(hls_dir, segment)

        if not os.path.isfile(segment_path):
            raise Http404("HLS segment not found.")

        return FileResponse(open(segment_path, "rb"), content_type="video/MP2T")