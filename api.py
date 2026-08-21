import httpx
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

# Импортируем конфиг, чтобы взять токен бота (поправь импорт, если у тебя он называется иначе)
from config_reader import config 

app = FastAPI()

# Разрешаем WebApp с Vercel стучаться к этому API
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"], 
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

class InvoiceRequest(BaseModel):
    user_id: int
    stars_amount: int

@app.post("/create-stars-invoice")
async def create_stars_invoice(req: InvoiceRequest):
    # Достаем токен (если в config_reader используется Pydantic BaseSettings)
    # Если у тебя там просто переменная, используй: bot_token = config.BOT_TOKEN
    bot_token = config.bot_token.get_secret_value() 
    
    url = f"https://api.telegram.org/bot{bot_token}/createInvoiceLink"
    
    payload = {
        "title": "Пополнение баланса",
        "description": f"Покупка {req.stars_amount} звёзд для ONYX",
        "payload": f"buy_{req.user_id}_{req.stars_amount}",
        "provider_token": "", # Для Stars оставляем пустым
        "currency": "XTR",
        "prices": [{"label": "Stars", "amount": req.stars_amount}]
    }
    
    async with httpx.AsyncClient() as client:
        response = await client.post(url, json=payload)
        data = response.json()
        
        if not data.get("ok"):
            raise HTTPException(status_code=400, detail=data.get("description"))
            
        return {"invoice_url": data["result"]}