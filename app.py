import re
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

@app.get("/ping")
async def wake_up():
    return {"status": "online"}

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

            # 1. Clica no botão inicial da tela de boas-vindas (Get Started / Next / Start)
            start_btn = page.locator(
                "button:has-text('Get started'), button:has-text('Get Started'), "
                "button:has-text('Start'), button:has-text('Next'), button:has-text('Continue'), "
                "a:has-text('Get started'), a:has-text('Start')"
            ).first
            if await start_btn.is_visible():
                await start_btn.click()
                await page.wait_for_timeout(3000)

            # 2. Caso apareça seleção de 7 dígitos ou 6 dígitos
            digit_choice = page.locator(f"text='{block_size} digits'").first
            if await digit_choice.is_visible():
                await digit_choice.click()
                await page.wait_for_timeout(2500)

            # 3. Procura os campos de entrada do ID de Instalação
            inputs = page.locator("input[type='text'], input[type='tel'], input[type='number']")
            count = await inputs.count()

            if count >= 9:
                for i in range(9):
                    await inputs.nth(i).fill(blocks[i])
            elif count > 0:
                await inputs.first.fill(clean_iid)
            else:
                # Lista os botões e textos visíveis na etapa atual para diagnóstico
                buttons_text = await page.locator("button, a[role='button']").all_inner_texts()
                page_snippet = (await page.inner_text("body"))[:350].replace("\n", " ")
                await browser.close()
                raise HTTPException(
                    status_code=422,
                    detail=f"Etapa intermediária detectada. Botões: {buttons_text} | Texto: {page_snippet}"
                )

            submit_btn = page.locator(
                "button[type='submit'], input[type='submit'], button:has-text('Submit'), button:has-text('Next'), button:has-text('Continue')"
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
                snippet = body_text[:350].replace("\n", " ")
                raise HTTPException(
                    status_code=422,
                    detail=f"Retorno da Microsoft: {snippet}"
                )

    except HTTPException as he:
        raise he
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Erro interno na automação: {str(e)}")
