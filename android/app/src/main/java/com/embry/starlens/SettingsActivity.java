package com.embry.starlens;

import android.annotation.SuppressLint;
import android.app.AlertDialog;
import android.content.Intent;
import android.content.SharedPreferences;
import android.os.Bundle;
import android.view.Gravity;
import android.widget.LinearLayout;
import android.widget.NumberPicker;
import android.widget.TextView;
import android.view.View;
import android.widget.Toast;
import org.json.JSONException;
import androidx.activity.result.ActivityResultLauncher;
import androidx.activity.result.contract.ActivityResultContracts;

@SuppressLint("SetTextI18n")
public final class SettingsActivity extends Screen {
    private final ActivityResultLauncher<String[]> pairingFile = registerForActivityResult(
            new ActivityResultContracts.OpenDocument(), uri -> {
                if (uri != null) startActivity(new Intent(this, PairActivity.class).setData(uri));
            });

    private TextView destination, queue, action, retry;
    private SharedPreferences prefs;
    private final Runnable update = new Runnable() {
        @Override public void run() {
            boolean paired=Inbox.paired(SettingsActivity.this);
            try {
                String origin=new Endpoint(prefs.getString("endpoint","{}")).origin;
                destination.setText(origin + "\nPhotos and clips send automatically.");
            } catch (JSONException | IllegalArgumentException e) {
                destination.setText("Pair once to send automatically. Until then, captures stay on this phone.");
            }
            action.setText(paired ? "Pair again" : "Scan code");
            int count=Inbox.ids(SettingsActivity.this).size();
            String detail="";
            for (String id: Inbox.ids(SettingsActivity.this)) {
                String error=prefs.getString("error."+id,"");
                if(!error.isEmpty()) { detail=" · "+error; break; }
            }
            queue.setText((count==0 ? "Outbox empty" : count + " waiting") + detail);
            retry.setVisibility(paired && count>0 ? View.VISIBLE:View.GONE);
            body.postDelayed(this,1000);
        }
    };

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        prefs=Inbox.prefs(this);
        heading("Settings","Camera");
        section("Agent inbox");
        destination=label("",15,MUTED,false);
        add(destination,5);
        action=button("Scan code",!Inbox.paired(this),v -> startActivity(new Intent(this, PairActivity.class)));
        add(action,14);
        add(button("Import pairing file", false, v -> pairingFile.launch(
                new String[]{"application/json", "application/octet-stream", "text/plain"})), 10);
        note("No camera? On this phone, open Set up in your Starlens site and download the private phone file.");
        queue=label("",15,SKY,true);
        add(queue,14);
        retry=button("Retry now",false,v -> {
            Inbox.resume(this,true);
            Toast.makeText(this,"Retry scheduled",Toast.LENGTH_SHORT).show();
        });
        add(retry,10);

        section("Keep new shares for");
        TextView days=button(dayText(),false,null);
        days.setOnClickListener(v -> {
            NumberPicker picker=new NumberPicker(this);
            picker.setMinValue(1);
            picker.setMaxValue(30);
            picker.setWrapSelectorWheel(false);
            picker.setValue(Inbox.days(this));
            new AlertDialog.Builder(this).setTitle("Days to keep new shares").setView(picker)
                    .setNegativeButton("Cancel",null).setPositiveButton("Save",(dialog,which) -> {
                        picker.clearFocus();
                        prefs.edit().putInt("days",picker.getValue()).apply();
                        days.setText(dayText());
                    }).show();
        });
        add(days,10);
        note("The timer starts when the inbox receives a file. Pending copies on this phone expire after the same interval or clear when sent.");

        section("Light on launch");
        LinearLayout lights=new LinearLayout(this);
        lights.setGravity(Gravity.CENTER);
        lights.setBackground(pill(PANEL));
        lights.setPadding(dp(4),dp(4),dp(4),dp(4));
        String[] modes={"torch","off","flash"};
        String[] titles={"Light on","Off","Flash"};
        for (int i=0;i<modes.length;i++) {
            String mode=modes[i];
            TextView b=button(titles[i],false,v -> {
                prefs.edit().putString("light",mode).apply();
                styleLights(lights);
            });
            b.setTag(mode);
            lights.addView(b,new LinearLayout.LayoutParams(0,dp(48),1));
        }
        styleLights(lights);
        add(lights,10);
        note("Light on lets you see reflections before shooting. Flash fires only for photos.");
        section("What gets shared");
        note("Only captures and library items you choose here. Originals can include location and other metadata. All agents connected to this inbox can read unexpired shares. Copies saved elsewhere have their own lifetime.");
    }
    private String dayText() {
        int n=Inbox.days(this);
        return n==1 ? "1 day" : n+" days";
    }
    private void styleLights(LinearLayout lights) {
        for(int i=0;i<lights.getChildCount();i++) {
            TextView b=(TextView)lights.getChildAt(i);
            boolean current=b.getTag().equals(Inbox.defaultLight(this));
            b.setSelected(current);
            b.setBackground(current ? pill(SKY):null);
            b.setTextColor(current ? INK:WHITE);
        }
    }
    @Override protected void onResume() { super.onResume(); update.run(); }
    @Override protected void onPause() { body.removeCallbacks(update); super.onPause(); }
}
