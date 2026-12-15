plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
    id("org.jetbrains.kotlin.plugin.serialization")
}

android {
    // the comments embed page is the server's own (server/static/embed/comments.tmpl), bundled so the app can load it itself
    sourceSets { getByName("main") { assets.srcDir("../../server/static/embed") } }
    namespace = "app.nimbus.android"
    compileSdk = 35

    defaultConfig {
        applicationId = "app.nimbus.android"
        minSdk = 26
        targetSdk = 35
        versionCode = (System.getenv("NIMBUS_VERSION_CODE") ?: "1").toInt()
        versionName = System.getenv("NIMBUS_VERSION_NAME") ?: "0.1.0-dev"
    }

    // A shared, PUBLIC debug key so every CI build has the same signature and installs over the previous one.
    // It proves nothing about who built the APK; swap in a private release key before any store listing.
    signingConfigs {
        getByName("debug") {
            storeFile = file("nimbus-debug.keystore")
            storePassword = "android"
            keyAlias = "androiddebugkey"
            keyPassword = "android"
        }
    }

    buildTypes {
        debug { isMinifyEnabled = false }
        release {
            isMinifyEnabled = false
            signingConfig = signingConfigs.getByName("debug")   // debug-signed until a real key exists
        }
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    buildFeatures { compose = true }
    lint {
        abortOnError = false
        checkReleaseBuilds = false
    }
    packaging { resources.excludes += "/META-INF/{AL2.0,LGPL2.1}" }
    testOptions {
        unitTests {
            isIncludeAndroidResources = true
            all {
                it.systemProperty("roborazzi.test.record", "true")
                it.systemProperty("robolectric.graphicsMode", "NATIVE")
                it.maxHeapSize = "2g"
                // screenshot tests are slow: plain unit tests run with -PnoShots
                if (project.hasProperty("noShots")) it.filter { excludeTestsMatching("app.nimbus.android.shots.*") }
                else if (project.hasProperty("onlyShots")) it.filter { includeTestsMatching("app.nimbus.android.shots.*") }
                it.testLogging { events("failed"); exceptionFormat = org.gradle.api.tasks.testing.logging.TestExceptionFormat.SHORT; showStackTraces = true }
            }
        }
    }
}

kotlin { compilerOptions { jvmTarget.set(org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17) } }

dependencies {
    val composeBom = platform("androidx.compose:compose-bom:2024.12.01")
    implementation(composeBom)
    implementation("androidx.core:core-ktx:1.15.0")
    implementation("androidx.core:core-splashscreen:1.0.1")
    implementation("androidx.activity:activity-compose:1.9.3")
    implementation("androidx.lifecycle:lifecycle-runtime-ktx:2.8.7")
    implementation("androidx.lifecycle:lifecycle-runtime-compose:2.8.7")
    implementation("androidx.lifecycle:lifecycle-viewmodel-compose:2.8.7")
    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.ui:ui-tooling-preview")
    implementation("androidx.compose.foundation:foundation")
    implementation("androidx.compose.material3:material3")
    implementation("androidx.compose.material:material-ripple")   // RippleAlpha, for the strong focus highlight on TVs
    implementation("androidx.compose.material3:material3-window-size-class")
    implementation("androidx.compose.material:material-icons-extended")
    implementation("androidx.window:window:1.3.0")
    implementation("androidx.datastore:datastore-preferences:1.1.1")
    implementation("androidx.work:work-runtime-ktx:2.10.0")
    implementation("com.google.android.gms:play-services-auth:21.3.0")   // Google Drive from the phone (Storage): Google's sign-in sheet, no client secret
    implementation("androidx.media3:media3-exoplayer:1.5.1")
    implementation("androidx.media3:media3-exoplayer-hls:1.5.1")   // converted streams (Quality menu) are HLS
    implementation("androidx.media3:media3-ui:1.5.1")
    implementation("androidx.media3:media3-effect:1.5.1")   // live upscaling pass (ui/player/Upscaler.kt)
    implementation("androidx.media3:media3-datasource-okhttp:1.5.1")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.9.0")
    implementation("org.jetbrains.kotlinx:kotlinx-serialization-json:1.7.3")
    implementation("com.squareup.okhttp3:okhttp:4.12.0")
    implementation("io.coil-kt:coil-compose:2.7.0")
    implementation("io.coil-kt:coil-svg:2.7.0")                    // built-in avatars are SVG
    implementation("com.journeyapps:zxing-android-embedded:4.3.0")
    implementation("org.nanohttpd:nanohttpd:2.3.1")                // the loopback server behind "Nimbus on this phone"
    implementation("com.google.zxing:core:3.4.1")
    implementation("com.google.android.gms:play-services-cast-framework:21.5.0")   // Chromecast (ui/player/Caster.kt)
    implementation("androidx.mediarouter:mediarouter:1.7.0")
    implementation("androidx.appcompat:appcompat:1.7.0")                            // the TV picker dialog needs an AppCompat theme

    testImplementation("junit:junit:4.13.2")
    testImplementation("org.jetbrains.kotlinx:kotlinx-coroutines-test:1.9.0")
    // real renders of the app's screens on the JVM (Robolectric + Roborazzi), uploaded by CI as PNGs
    testImplementation("org.robolectric:robolectric:4.16")
    testImplementation("androidx.test.ext:junit:1.2.1")
    testImplementation("androidx.compose.ui:ui-test-junit4")
    testImplementation("io.github.takahirom.roborazzi:roborazzi:1.32.2")
    testImplementation("io.github.takahirom.roborazzi:roborazzi-compose:1.32.2")
    testImplementation("com.squareup.okhttp3:mockwebserver:4.12.0")
    debugImplementation("androidx.compose.ui:ui-test-manifest")
}
