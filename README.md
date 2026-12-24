# বাংলা শোবিজ ডেস্ক — চালু করার নিয়ম
1. GitHub-এ নতুন একটি public repository খুলুন।
2. এই ফোল্ডারের সব ফাইল আপলোড করুন। `.github/workflows/hourly.yml` ঠিক এই পথেই থাকতে হবে
   (ফোল্ডারটি লুকানো দেখালে: Add file → Create new file → নামে পুরো পথ লিখে ভেতরের লেখা পেস্ট করুন)।
3. Settings → Actions → General → Workflow permissions → "Read and write" বেছে নিন।
4. Settings → Pages → Deploy from a branch → main / root।
5. Actions → hourly-news → Run workflow। শেষ হলে Pages-এর লিংক খুলুন।

নতুন সাইট: পেজের উৎস তালিকা → "নতুন ওয়েবসাইট", অথবা sites.json ফাইলে লিংক যোগ করুন।
কোনো সাইট থেকে ০টি খবর এলে Actions-এর লগ দেখুন (links=… kept=…)।
