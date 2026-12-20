package com.embry.starlens;

import android.app.Application;

public final class StarlensApp extends Application {
    @Override public void onCreate() {
        super.onCreate();
        Inbox.init(this);
    }
}
