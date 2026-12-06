PIXELAI — QUICK START (Windows / VS Code)

1) ZIP extract করে folder-টি VS Code-এ Open Folder করুন।
2) VS Code Terminal খুলুন।
3) এই command দিন:

   py -m venv .venv
   .venv\Scripts\activate
   py -m pip install -r requirements.txt

4) .env.example ফাইল copy করে নতুন .env বানান।
5) Cloudflare AI-এর CF_API_TOKEN এবং CF_ACCOUNT_ID নিজের credentials দিয়ে পূরণ করুন।
   FLASK_SECRET_KEY-ও নিজের random secret দিয়ে বদলান।
6) চালু করুন:

   py app.py

7) Browser-এ খুলুন: http://127.0.0.1:5000

গুরুত্বপূর্ণ:
- এই build-এ Free ৳0 / দিনে 5, Pro ৳249 / মাসে / দিনে 30,
  Ultra ৳420 / মাসে / দিনে 75 রাখা হয়েছে।
- Paid plan checkout/payment gateway এখনো যুক্ত নয়। Subscribe চাপলে টাকা কাটবে না,
  paid plan-ও activate হবে না।
- Ultra-র 4K upscaling feature ভবিষ্যতের জন্য দেখানো হয়েছে; upscaler এখনো যুক্ত নয়।
- আগের pixelai.db থাকলে এই folder-এ copy করলে existing compatible user/history data থাকবে।
  Database না থাকলে app নিজে তৈরি করবে।
- নিজের পুরোনো .env, pixelai.db এবং static/generated folder থাকলে নতুন project-এ
  সেগুলো আলাদা করে copy করুন। ZIP-এ secret/API key রাখা হয়নি।
