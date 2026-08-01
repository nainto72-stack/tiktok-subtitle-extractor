import os
import sys
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from typing import List, Optional
from openai import OpenAI

# 부모 디렉토리 임포트 패스 추가 (tiktok_extractor.py 재사용)
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import tiktok_extractor

app = FastAPI(title="Tiktok Subtitle Extractor API", version="1.0.0")

# CORS 미들웨어 추가 - Firebase 배포 웹앱과의 통신 허용
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # 실무 개발 편의성을 위해 모든 도메인 허용
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Pydantic 모델 정의
class ExtractRequest(BaseModel):
    urls: List[str]
    openai_key: Optional[str] = None
    limit: Optional[int] = 5

class ProductInfo(BaseModel):
    num: str
    title: str
    url: str

@app.get("/api/products")
def get_products():
    """인포크링크의 등록 상품 목록 동기화 API"""
    try:
        products_dict = tiktok_extractor.get_inpock_products()
        result = []
        for num, info in products_dict.items():
            result.append({
                "num": num,
                "title": info["original_title"],
                "url": info["url"]
            })
        return {"success": True, "products": result}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/extract")
def extract_subtitles(request: ExtractRequest):
    """틱톡 영상들로부터 자막 추출 및 상품 분류 실행 API"""
    if not request.urls:
        raise HTTPException(status_code=400, detail="동영상 URL 목록이 비어있습니다.")
        
    try:
        # 1. 인포크 상품 DB 동기화
        products = tiktok_extractor.get_inpock_products()
        
        # 2. OpenAI 클라이언트 세팅
        openai_client = None
        if request.openai_key:
            openai_client = OpenAI(api_key=request.openai_key)
        
        results = []
        
        # 3. 비디오별 순회 분석
        # request.limit 개수만큼 슬라이싱
        target_urls = request.urls[:request.limit]
        for url in target_urls:
            url = url.strip()
            if not url:
                continue
                
            tiktok_extractor.log(f"[API] 비디오 처리 시작: {url}")
            script_text = ""
            source_type = "Extraction Failed"
            matched_num = None
            product_title = ""
            product_url = ""
            
            # 자막/STT 추출 실행
            try:
                script_text, source_type = tiktok_extractor.extract_video_script(url, openai_client)
            except Exception as ex:
                tiktok_extractor.error_log(f"자막 추출 오류 ({url}): {ex}")
                source_type = f"Error: {str(ex)}"
                
            # 매칭 시도
            # 틱톡 URL 내의 ID 및 비디오 정보 가상화 (매칭용)
            # 여기서는 비디오 캡션 정보가 API 레벨에서 개별 요청 시 없을 수 있으므로
            # 자막 텍스트 본문 내에서만 매칭 번호 패턴을 찾습니다.
            if script_text:
                patterns = [
                    r'#(\d+)',
                    r'(\d+)번',
                    r'No\.?\s*(\d+)',
                    r'\b(\d{4})\b'
                ]
                for pattern in patterns:
                    import re
                    matches = re.findall(pattern, script_text, re.IGNORECASE)
                    if matches:
                        for num in matches:
                            if num in products:
                                matched_num = num
                                break
                    if matched_num:
                        break
            
            # 매칭 정보 취합
            if matched_num:
                product_title = products[matched_num]["original_title"]
                product_url = products[matched_num]["url"]
                
            results.append({
                "url": url,
                "script": script_text,
                "source": source_type,
                "matched": matched_num is not None,
                "product_num": matched_num,
                "product_title": product_title,
                "product_url": product_url
            })
            
        return {
            "success": True,
            "processed_count": len(results),
            "results": results
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app:app", host="127.0.0.1", port=8000, reload=True)
