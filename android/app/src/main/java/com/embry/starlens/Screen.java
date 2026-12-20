package com.embry.starlens;

import android.annotation.SuppressLint;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.os.Bundle;
import android.view.Gravity;
import android.view.View;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import androidx.activity.ComponentActivity;
import androidx.core.graphics.Insets;
import androidx.core.view.ViewCompat;
import androidx.core.view.WindowCompat;
import androidx.core.view.WindowInsetsCompat;
import static android.view.ViewGroup.LayoutParams.MATCH_PARENT;
import static android.view.ViewGroup.LayoutParams.WRAP_CONTENT;

@SuppressLint("SetTextI18n")
abstract class Screen extends ComponentActivity {
    static final int SKY=0xFFA7DCFF, WHITE=0xFFEFF7FF, MUTED=0xFFB6C6D5,
            PANEL=0xFF182432, INK=0xFF090F18;
    LinearLayout body;
    int dp(float n) { return Math.round(n * getResources().getDisplayMetrics().density); }

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        WindowCompat.setDecorFitsSystemWindows(getWindow(),false);
        ScrollView scroll = new ScrollView(this);
        scroll.setBackgroundColor(INK);
        ViewCompat.setOnApplyWindowInsetsListener(scroll,(v,w) -> {
            Insets i=w.getInsets(WindowInsetsCompat.Type.systemBars()|WindowInsetsCompat.Type.displayCutout());
            v.setPadding(i.left,i.top,i.right,i.bottom);
            return w;
        });
        body=new LinearLayout(this);
        body.setOrientation(LinearLayout.VERTICAL);
        body.setPadding(dp(23),dp(12),dp(23),dp(32));
        scroll.addView(body,new ScrollView.LayoutParams(MATCH_PARENT, WRAP_CONTENT));
        setContentView(scroll);
    }

    void add(View v, int margin) {
        LinearLayout.LayoutParams layout=new LinearLayout.LayoutParams(MATCH_PARENT,WRAP_CONTENT);
        layout.topMargin=dp(margin);
        body.addView(v,layout);
    }
    TextView label(String s,int size,int color,boolean medium) {
        TextView v=new TextView(this);
        v.setText(s);
        v.setTextSize(size);
        v.setTextColor(color);
        v.setLineSpacing(dp(2),1);
        if(medium) v.setTypeface(Typeface.create("sans-serif-medium",Typeface.NORMAL));
        return v;
    }
    void heading(String s,String back) {
        TextView up=label("‹   "+back,17,SKY,true);
        up.setMinHeight(dp(48));
        up.setGravity(Gravity.CENTER_VERTICAL);
        up.setOnClickListener(v -> finish());
        add(up,0);
        add(label(s,29,WHITE,true),8);
    }
    void section(String title) {
        add(label(title,18,WHITE,true),24);
    }
    void note(String s) { add(label(s,15,MUTED,false),6); }
    GradientDrawable pill(int color) {
        GradientDrawable bg=new GradientDrawable();
        bg.setColor(color);
        bg.setCornerRadius(dp(28));
        return bg;
    }
    TextView button(String s,boolean primary,View.OnClickListener click) {
        TextView b=label(s,16,primary ? INK:SKY,true);
        b.setGravity(Gravity.CENTER);
        b.setMinHeight(dp(50));
        b.setBackground(pill(primary ? SKY:PANEL));
        b.setOnClickListener(click);
        b.setFocusable(true);
        b.setAccessibilityDelegate(new View.AccessibilityDelegate() {
            @Override public void onInitializeAccessibilityNodeInfo(View host, android.view.accessibility.AccessibilityNodeInfo info) {
                super.onInitializeAccessibilityNodeInfo(host, info);
                info.setClassName("android.widget.Button");
            }
        });
        return b;
    }
}
