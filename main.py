import os
import psycopg2
from flask import Flask, request, render_template_string, redirect
from langdetect import detect
from twilio.rest import Client
from sentence_transformers import SentenceTransformer, util

# ---------------- CONFIGURATION ----------------
DATABASE_URL = "postgresql://postgres:N8rUErX3JKWwb3sR@db.nvjbwvsddeqvsfvxqmhz.supabase.co:5432/postgres"

WHATSAPP_FROM = 'whatsapp:+14155238886'   # Sandbox Twilio
WHATSAPP_TO = 'whatsapp:+237677612770'   # Ton numéro pour notifications
TWILIO_ACCOUNT_SID = "AC87a474844e43f297bcfea7efd0eff52e"
TWILIO_AUTH_TOKEN = "d005787b43082b2c22d459ff4194922f"

client = Client(TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN)
conn = psycopg2.connect(DATABASE_URL)
cursor = conn.cursor()

app = Flask(__name__)
model = SentenceTransformer('sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2')

# ---------------- INTENTS ----------------
intent_texts = {
    "ask_price": ["What is the price?", "Combien ça coûte?", "Price info", "Prix du produit"],
    "delivery_time": ["Delivery time", "Quand sera livré?", "Shipping time", "Délai de livraison"],
    "product_availability": ["Is the product available?", "Produit en stock?", "Available?", "En stock?"],
    "support_request": ["I need help", "J'ai besoin d'aide", "Support", "Assistance"]
}
intent_embeddings = {k: model.encode(v, convert_to_tensor=True) for k, v in intent_texts.items()}

# ---------------- FUNCTIONS ----------------
def detect_language(message):
    try:
        lang = detect(message)
        return 'fr' if lang == 'fr' else 'en'
    except:
        return 'en'

def analyze_intent(message, language):
    message_embedding = model.encode(message, convert_to_tensor=True)
    best_intent, best_score = None, -1
    for intent, embeddings in intent_embeddings.items():
        sim = util.cos_sim(message_embedding, embeddings)
        score = sim.max().item()
        if score > best_score:
            best_score = score
            best_intent = intent
    return best_intent

def get_response(message, language, sender):
    intent = analyze_intent(message, language)
    cursor.execute("SELECT response FROM responses WHERE intent=%s AND language=%s", (intent, language))
    result = cursor.fetchone()
    if result:
        return result[0]
    else:
        cursor.execute(
            "INSERT INTO unknown_queries (client_id, message, language) VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
            (sender, message, language)
        )
        conn.commit()
        client.messages.create(
            body=f"🚨 Nouvelle requête inconnue:\n{message}",
            from_=WHATSAPP_FROM,
            to=WHATSAPP_TO
        )
        return "Merci pour votre message. Nous allons vous répondre bientôt." if language=="fr" else "Thank you for your message. We will get back to you soon."

# ---------------- WHATSAPP WEBHOOK ----------------
@app.route("/webhook", methods=["POST"])
def webhook():
    incoming_msg = request.values.get('Body', '')
    sender = request.values.get('From', '')
    response = get_response(incoming_msg, detect_language(incoming_msg), sender)
    client.messages.create(
        body=response,
        from_=WHATSAPP_FROM,
        to=sender
    )
    return "OK", 200

# ---------------- DASHBOARD ----------------
dashboard_template = """
<!doctype html>
<title>GSM Assistant Dashboard</title>
<h1>Requêtes inconnues</h1>
<a href="/responses">Voir / Modifier toutes les réponses</a>
<table border=1>
<tr><th>ID</th><th>Client</th><th>Message</th><th>Langue</th><th>Réponse</th><th>Action</th></tr>
{% for row in rows %}
<tr>
  <form method="post" action="/respond/{{ row[0] }}">
  <td>{{ row[0] }}</td>
  <td>{{ row[1] }}</td>
  <td>{{ row[2] }}</td>
  <td>{{ row[3] }}</td>
  <td><input type="text" name="response" value="{{ row[4] or '' }}" required></td>
  <td>
    <button type="submit">Envoyer</button>
    <a href="/delete_unknown/{{ row[0] }}">Supprimer</a>
  </td>
  </form>
</tr>
{% endfor %}
</table>

<h2>Ajouter nouvelle réponse manuellement</h2>
<form method="post" action="/add_response">
  Intent: <input type="text" name="intent" required>
  Langue (fr/en): <input type="text" name="language" required>
  Réponse: <input type="text" name="response" required>
  <button type="submit">Ajouter</button>
</form>
"""

responses_template = """
<!doctype html>
<title>GSM Assistant Responses</title>
<h1>Toutes les réponses</h1>
<a href="/dashboard">Retour Dashboard</a>
<table border=1>
<tr><th>ID</th><th>Intent</th><th>Langue</th><th>Réponse</th><th>Actions</th></tr>
{% for row in rows %}
<tr>
  <form method="post" action="/update_response/{{ row[0] }}">
  <td>{{ row[0] }}</td>
  <td><input type="text" name="intent" value="{{ row[1] }}" required></td>
  <td><input type="text" name="language" value="{{ row[2] }}" required></td>
  <td><input type="text" name="response" value="{{ row[3] }}" required></td>
  <td>
    <button type="submit">Modifier</button>
    <a href="/delete_response/{{ row[0] }}">Supprimer</a>
  </td>
  </form>
</tr>
{% endfor %}
</table>
"""

@app.route("/dashboard")
def dashboard():
    cursor.execute("SELECT id, client_id, message, language, response FROM unknown_queries ORDER BY id DESC")
    rows = cursor.fetchall()
    return render_template_string(dashboard_template, rows=rows)

@app.route("/responses")
def responses():
    cursor.execute("SELECT id, intent, language, response FROM responses ORDER BY id DESC")
    rows = cursor.fetchall()
    return render_template_string(responses_template, rows=rows)

@app.route("/respond/<int:query_id>", methods=["POST"])
def respond(query_id):
    response_text = request.form["response"]
    cursor.execute("SELECT message, language FROM unknown_queries WHERE id=%s", (query_id,))
    message_data = cursor.fetchone()
    message, language = message_data
    intent = analyze_intent(message, language)
    cursor.execute(
        "INSERT INTO responses (intent, language, response) VALUES (%s, %s, %s)",
        (intent, language, response_text)
    )
    cursor.execute("UPDATE unknown_queries SET response=%s WHERE id=%s", (response_text, query_id))
    conn.commit()
    return redirect("/dashboard")

@app.route("/delete_unknown/<int:query_id>")
def delete_unknown(query_id):
    cursor.execute("DELETE FROM unknown_queries WHERE id=%s", (query_id,))
    conn.commit()
    return redirect("/dashboard")

@app.route("/add_response", methods=["POST"])
def add_response():
    intent = request.form["intent"]
    language = request.form["language"]
    response_text = request.form["response"]
    cursor.execute(
        "INSERT INTO responses (intent, language, response) VALUES (%s, %s, %s)",
        (intent, language, response_text)
    )
    conn.commit()
    return redirect("/dashboard")

@app.route("/update_response/<int:response_id>", methods=["POST"])
def update_response(response_id):
    intent = request.form["intent"]
    language = request.form["language"]
    response_text = request.form["response"]
    cursor.execute(
        "UPDATE responses SET intent=%s, language=%s, response=%s WHERE id=%s",
        (intent, language, response_text, response_id)
    )
    conn.commit()
    return redirect("/responses")

@app.route("/delete_response/<int:response_id>")
def delete_response(response_id):
    cursor.execute("DELETE FROM responses WHERE id=%s", (response_id,))
    conn.commit()
    return redirect("/responses")

if __name__ == "__main__":
    import os

port = int(os.environ.get("PORT", 10000))
app.run(host="0.0.0.0", port=port)
