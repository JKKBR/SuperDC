import re
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from playwright.async_api import async_playwright

app = FastAPI()

# Libera requisições vindas do seu GitHub Pages
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

class ActivationRequest(BaseModel):
    iid: str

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
            # Flags essenciais para rodar dentro dos 512 MB de RAM do Render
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

            await page.goto("https://visualivr.microsoft.com/", timeout=35000, wait_until="networkidle")

            inputs = page.locator("input[type='text'], input[type='tel'], input[type='number']")
            count = await inputs.count()

            if count >= 9:
                for i in range(9):
                    await inputs.nth(i).fill(blocks[i])
            else:
                await inputs.first.fill(clean_iid)

            submit_btn = page.locator("button[type='submit'], input[type='submit'], button:has-text('Submit'), button:has-text('Enviar'), button:has-text('Next')").first
            await submit_btn.click()

            await page.wait_for_timeout(5000)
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
                raise HTTPException(
                    status_code=422,
                    detail="Não foi possível obter o ID de Confirmação. A chave pode estar bloqueada, excedido o limite ou o portal solicitou verificação adicional."
                )

    except HTTPException as he:
        raise he
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Erro interno na automação: {str(e)}")