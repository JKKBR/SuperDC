import os
import re
import asyncio
import httpx
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from playwright.async_api import async_playwright

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

class ActivationRequest(BaseModel):
    iid: str

MS_PORTAL_URL = "https://visualsupport.microsoft.com/"
CAPTCHA_API_KEY = os.getenv("CAPTCHA_API_KEY", "")

async def solve_image_captcha_2captcha(base64_image: str) -> str:
    if not CAPTCHA_API_KEY:
        raise Exception("Variável CAPTCHA_API_KEY não configurada no Render.")
    
    async with httpx.AsyncClient() as client:
        # Envia a imagem em base64 para o 2Captcha
        res = await client.post(
            "http://2captcha.com/in.php",
            data={
                "key": CAPTCHA_API_KEY,
                "method": "base64",
                "body": base64_image,
                "json": 1
            }
        )
        data = res.json()
        if data.get("status") != 1:
            raise Exception(f"Erro ao enviar captcha: {data.get('request')}")
        
        captcha_id = data["request"]

        # Aguarda a resolução (verifica a cada 3 segundos)
        for _ in range(15):
            await asyncio.sleep(3)
            check = await client.get(
                "http://2captcha.com/res.php",
                params={
                    "key": CAPTCHA_API_KEY,
                    "action": "get",
                    "id": captcha_id,
                    "json": 1
                }
            )
            res_data = check.json()
            if res_data.get("status") == 1:
                return res_data["request"]
            if res_data.get("request") != "CAPCHA_NOT_READY":
                raise Exception(f"Falha na resolução: {res_data.get('request')}")
        
        raise Exception("Tempo esgotado aguardando resolução do captcha.")

@app.get("/ping")
async def wake_up():
    return {"status": "online", "captcha_configured": bool(CAPTCHA_API_KEY)}

@app.post("/api/activate")
async def get_confirmation_id(data: ActivationRequest):
    clean_iid = re.sub(r"\D", "", data.iid)

    if len(clean_iid) not in (54, 63):
        raise HTTPException(
            status_code=400,
            detail=f"ID de Instalação inválido. Esperado 54 ou 63 dígitos, recebido {len(clean_iid)}."
        )

    block_size = len(clean_iid) // 9
    blocks = [clean_iid[i:i + block_size] for i in range(0, len(clean_iid), block_size)]

    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch(
                headless=True,
                args=[
                    "--no-sandbox",
                    "--disable-setuid-sandbox",
                    "--disable-dev-shm-usage",
                    "--disable-gpu",
                    "--no-zygote",
                    "--single-process"
                ]
            )
            context = await browser.new_context(
                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
            )
            page = await context.new_page()

            await page.goto(MS_PORTAL_URL, timeout=45000, wait_until="networkidle")
            await page.wait_for_timeout(2000)

            # Clica no botão inicial da tela de boas-vindas
            start_btn = page.locator(
                "button:has-text('Get started'), button:has-text('Get Started'), "
                "button:has-text('Start'), button:has-text('Next')"
            ).first
            if await start_btn.is_visible():
                await start_btn.click()

            # Aguarda o carregamento completo da sessão do Captcha (8 segundos)
            await page.wait_for_timeout(8000)

            # Verifica todos os frames carregados na página para identificar o tipo de Captcha
            frame_urls = [f.url for f in page.frames if f.url and f.url != "about:blank"]
            
            # Procura se há imagem de captcha HIP da Microsoft
            captcha_img = page.locator("img[src*='hip'], img[alt*='captcha' i], img[id*='hip' i]").first
            if await captcha_img.is_visible():
                import base64
                img_bytes = await captcha_img.screenshot()
                b64_img = base64.b64encode(img_bytes).decode("utf-8")
                
                solucao = await solve_image_captcha_2captcha(b64_img)
                
                captcha_input = page.locator("input[type='text']").first
                await captcha_input.fill(solucao)
                await page.keyboard.press("Enter")
                await page.wait_for_timeout(4000)

            # Verifica se já avançou para a seleção de dígitos ou campos do IID
            digit_choice = page.locator(f"text='{block_size} digits'").first
            if await digit_choice.is_visible():
                await digit_choice.click()
                await page.wait_for_timeout(2500)

            inputs = page.locator("input[type='text'], input[type='tel'], input[type='number']")
            count = await inputs.count()

            if count >= 9:
                for i in range(9):
                    await inputs.nth(i).fill(blocks[i])
            elif count > 0 and not await captcha_img.is_visible():
                await inputs.first.fill(clean_iid)
            else:
                body_snippet = (await page.inner_text("body"))[:250].replace("\n", " ")
                await browser.close()
                raise HTTPException(
                    status_code=422,
                    detail=f"Aguardando tratamento de Captcha. Frames detectados: {frame_urls} | Texto: {body_snippet}"
                )

            submit_btn = page.locator(
                "button[type='submit'], input[type='submit'], button:has-text('Submit'), button:has-text('Next')"
            ).first
            if await submit_btn.is_visible():
                await submit_btn.click()

            await page.wait_for_timeout(6000)
            body_text = await page.inner_text("body")
            await browser.close()

            cid_blocks = re.findall(r"\b\d{6}\b", body_text)
            if len(cid_blocks) >= 8:
                final_cid = cid_blocks[:8]
                return {
                    "status": "success",
                    "cid_blocks": final_cid,
                    "cid_formatted": "-".join(final_cid)
                }
            else:
                snippet = body_text[:300].replace("\n", " ")
                raise HTTPException(status_code=422, detail=f"Retorno: {snippet}")

    except HTTPException as he:
        raise he
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Erro interno na automação: {str(e)}")
