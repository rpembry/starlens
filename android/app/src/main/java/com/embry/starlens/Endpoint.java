package com.embry.starlens;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.IOException;
import java.net.URI;
import java.net.URL;
import javax.net.ssl.HttpsURLConnection;

/** A private pairing QR is the only place provisioned credentials enter the app. */
final class Endpoint {
    final String origin;
    private final String token, clientId, clientSecret;

    Endpoint(String raw) throws JSONException {
        JSONObject obj = new JSONObject(raw);
        if (obj.getInt("starlens") != 1) throw new JSONException("Unsupported pairing version");
        URI uri = URI.create(obj.getString("url"));
        if (!"https".equals(uri.getScheme()) || uri.getHost() == null || uri.getUserInfo() != null
                || uri.getRawQuery() != null || uri.getRawFragment() != null || !uri.getPath().isEmpty()) {
            throw new JSONException("Expected an HTTPS origin");
        }
        origin = uri.toASCIIString();
        token = obj.optString("token");
        clientId = obj.optString("client_id");
        clientSecret = obj.optString("client_secret");
        if (token.isEmpty() == clientId.isEmpty() || clientId.isEmpty() != clientSecret.isEmpty()) {
            throw new JSONException("Incomplete pairing");
        }
    }

    HttpsURLConnection open(String path) throws IOException {
        HttpsURLConnection c = (HttpsURLConnection)new URL(origin + path).openConnection();
        c.setInstanceFollowRedirects(false);
        c.setUseCaches(false);
        c.setRequestProperty("User-Agent", "Starlens-Android/1.0");
        c.setConnectTimeout(12000);
        c.setReadTimeout(60000);
        if (!token.isEmpty()) c.setRequestProperty("Authorization", "Bearer " + token);
        if (!clientId.isEmpty()) {
            c.setRequestProperty("CF-Access-Client-Id", clientId);
            c.setRequestProperty("CF-Access-Client-Secret", clientSecret);
        }
        return c;
    }

    boolean verify() throws IOException {
        HttpsURLConnection c = open("/v1/check");
        try {
            return c.getResponseCode() == 200 && "1".equals(c.getHeaderField("X-Starlens"));
        } finally {
            c.disconnect();
        }
    }
}
