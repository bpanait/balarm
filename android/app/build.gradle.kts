plugins {
    id("com.android.application")
}

// Firebase config is a secret-ish per-project file that is never committed. Without it
// the app still builds (push is reported as unavailable on the readiness screen).
if (file("google-services.json").exists()) {
    apply(plugin = "com.google.gms.google-services")
}

val releaseKeystore: String? = System.getenv("BALARM_KEYSTORE_FILE")

android {
    namespace = "io.github.bpanait.balarm"
    compileSdk = 37

    defaultConfig {
        applicationId = "io.github.bpanait.balarm"
        minSdk = 34
        targetSdk = 37
        versionCode = (System.getenv("BALARM_VERSION_CODE") ?: "1").toInt()
        versionName = System.getenv("BALARM_VERSION_NAME") ?: "0.1.0"
    }

    signingConfigs {
        if (releaseKeystore != null) {
            create("release") {
                storeFile = file(releaseKeystore)
                storePassword = System.getenv("BALARM_KEYSTORE_PASSWORD")
                keyAlias = System.getenv("BALARM_KEY_ALIAS")
                keyPassword = System.getenv("BALARM_KEY_PASSWORD")
            }
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            signingConfig = if (releaseKeystore != null) signingConfigs.getByName("release") else null
        }
        // Release code and config, debug-signed, allowed to reach a test backend on the
        // emulator host (10.0.2.2) over plain HTTP. Used only by the E2E suite.
        create("e2e") {
            initWith(getByName("release"))
            signingConfig = signingConfigs.getByName("debug")
            matchingFallbacks += listOf("release")
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    buildFeatures {
        buildConfig = true
    }
}

dependencies {
    implementation(platform("com.google.firebase:firebase-bom:35.3.0"))
    implementation("com.google.firebase:firebase-messaging")
    implementation("com.google.firebase:firebase-installations")
    implementation("androidx.core:core-ktx:1.19.1")
    implementation("androidx.work:work-runtime:2.12.0")
    // QR codes for pairing invitations (encoder only; scanning is left to the camera app).
    implementation("com.google.zxing:core:3.6.0")

    testImplementation("junit:junit:4.13.2")
}
