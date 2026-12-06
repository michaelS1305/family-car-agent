import java.util.Properties
import java.util.Base64
plugins {
    id("com.google.gms.google-services")
    id("com.android.application")
    id("org.jetbrains.kotlin.plugin.compose")
}
data class FcaEnvironment(val id: String, val label: String, val backend: String, val project: String) {
    val supabase get() = "https://$project.supabase.co"
    val callback get() = "$id://auth/callback"
}
val environments = mapOf(
    "dev" to FcaEnvironment("il.fca.companion.dev", "FCA Companion Dev",
        "https://family-car-agent-dev.onrender.com", "jouhqvbxhsvkluwkqmdg"),
    "prod" to FcaEnvironment("com.familycaragent.app", "Family Car Agent",
        "https://family-car-agent.onrender.com", "xrgijytfigcuxmdktvmd"),
)
fun validateConfiguration(env: FcaEnvironment, config: Properties) {
    mapOf("FCA_BASE_URL" to env.backend, "SUPABASE_URL" to env.supabase,
        "OAUTH_CALLBACK_URI" to env.callback).forEach { (name, expected) ->
        require(config.getProperty(name) == expected) { "$name is missing or does not match the selected FCA environment" }
    }
    val key = config.getProperty("SUPABASE_PUBLISHABLE_KEY", "")
    // Do not include the supplied value (or parsing exceptions) in build errors.
    val publicKey = key.matches(Regex("sb_publishable_[A-Za-z0-9_-]+"))
    val legacyAnon = runCatching {
        require(key.matches(Regex("[A-Za-z0-9_-]+\\.[A-Za-z0-9_-]+\\.[A-Za-z0-9_-]+")))
        val parts = key.split('.')
        require(parts.size == 3)
        val claims = groovy.json.JsonSlurper().parseText(
            String(Base64.getUrlDecoder().decode(parts[1]), Charsets.UTF_8)) as Map<*, *>
        claims["role"] == "anon" && claims["ref"] == env.project
    }.getOrDefault(false)
    require(publicKey || legacyAnon) { "SUPABASE_PUBLISHABLE_KEY must be a public publishable key or this project's legacy anon key" }
}
fun quoted(value: String) = "\"" + value.replace("\\", "\\\\").replace("\"", "\\\"")
    .replace("\n", "\\n").replace("\r", "\\r") + "\""
val configurations = environments.mapValues { (flavor, _) ->
    Properties().apply {
        rootProject.file("fca.$flavor.properties").takeIf { it.exists() }?.inputStream()?.use { load(it) }
    }
}
// Dev-only Maps credential. Never reuse the backend Geocoding credential.
val devMapsKey = providers.environmentVariable("FCA_ANDROID_DEV_MAPS_API_KEY").orNull
    ?: configurations.getValue("dev").getProperty("MAPS_API_KEY", "")
val prodMapsKey = providers.environmentVariable("FCA_ANDROID_PROD_MAPS_API_KEY").orNull
    ?: configurations.getValue("prod").getProperty("MAPS_API_KEY", "")
fun validMapsKey(value: String) = value.matches(Regex("AIza[A-Za-z0-9_-]{35}"))
// Explicit opt-in; signing secrets are supplied only to the release build process.
val productionRelease = providers.gradleProperty("fcaProductionRelease").orNull == "true"
fun signingValue(name: String): String = providers.environmentVariable(name).orNull
    ?.takeIf { it.isNotBlank() } ?: throw GradleException("Missing Production signing input: $name")
android {
    namespace = "il.fca.companion"
    compileSdk = 36
    defaultConfig {
        applicationId = "com.familycaragent.app"
        minSdk = 34
        targetSdk = 36
        versionCode = 1
        versionName = "0.1"
    }
    flavorDimensions += "environment"
    if (productionRelease) {
        signingConfigs.create("productionUpload") {
            storeFile = file(signingValue("FCA_ANDROID_KEYSTORE_FILE"))
            require(storeFile!!.isFile) { "Production signing file unavailable" }
            storePassword = signingValue("FCA_ANDROID_KEYSTORE_PASSWORD")
            keyAlias = signingValue("FCA_ANDROID_KEY_ALIAS")
            keyPassword = signingValue("FCA_ANDROID_KEY_PASSWORD")
        }
    }
    productFlavors {
        environments.forEach { (flavor, env) ->
            create(flavor) {
                dimension = "environment"
                applicationId = env.id
                if (flavor == "prod") {
                    versionCode = 2
                    versionName = "1.0.0"
                    if (productionRelease) signingConfig = signingConfigs.getByName("productionUpload")
                }
                resValue("string", "app_name", env.label)
                // Public identifiers, not credentials. Commercial activation is a separate approval.
                buildConfigField("boolean", "ADS_COMMERCIAL_ENABLED", "false")
                buildConfigField("String", "ADMOB_APP_ID", quoted(if (flavor == "dev")
                    "ca-app-pub-3940256099942544~3347511713" else "ca-app-pub-4255505944686587~7388881216"))
                buildConfigField("String", "ADMOB_NATIVE_UNIT_ID", quoted(if (flavor == "dev")
                    "ca-app-pub-3940256099942544/2247696110" else "ca-app-pub-4255505944686587/9866211603"))
                manifestPlaceholders["admobAppId"] = if (flavor == "dev")
                    "ca-app-pub-3940256099942544~3347511713" else "ca-app-pub-4255505944686587~7388881216"
                manifestPlaceholders["oauthScheme"] = env.id
                buildConfigField("boolean", "ADDRESS_MAPS_ENABLED", (if (flavor == "dev") devMapsKey.isNotBlank() else validMapsKey(prodMapsKey)).toString())
                if (flavor == "dev") manifestPlaceholders["devMapsApiKey"] = devMapsKey
                else manifestPlaceholders["prodMapsApiKey"] = prodMapsKey
                buildConfigField("String", "FCA_BASE_URL", quoted(env.backend))
                buildConfigField("String", "SUPABASE_URL", quoted(env.supabase))
                buildConfigField("String", "OAUTH_CALLBACK_URI", quoted(env.callback))
                buildConfigField("String", "SUPABASE_PUBLISHABLE_KEY",
                    quoted(configurations.getValue(flavor).getProperty("SUPABASE_PUBLISHABLE_KEY", "")))
            }
        }
    }
    buildFeatures { buildConfig = true; resValues = true; compose = true }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    testOptions { unitTests.isIncludeAndroidResources = true }
}
androidComponents.onVariants { variant ->
    val flavor = variant.productFlavors.single { it.first == "environment" }.second
    val suffix = variant.name.replaceFirstChar { it.uppercaseChar() }
    val validation = tasks.register("validate${suffix}Environment") {
        doLast {
            if (variant.name == "prodRelease") {
                require(validMapsKey(prodMapsKey) && prodMapsKey != "AIza" + "0".repeat(35)) {
                    "Production Release requires a non-fixture Production Maps key"
                }
                require(productionRelease) { "Production Release requires explicit -PfcaProductionRelease=true and owner-provided signing inputs" }
                require(!configurations.getValue("prod").getProperty("SUPABASE_PUBLISHABLE_KEY", "").contains("fixture")) {
                    "Production Release cannot use a test configuration fixture"
                }
            }
            try { validateConfiguration(environments.getValue(flavor), configurations.getValue(flavor)) }
            catch (e: IllegalArgumentException) {
                throw GradleException("Invalid fca.$flavor.properties: ${e.message}")
            }
        }
    }
    tasks.configureEach {
        if (name == "pre${suffix}Build" || name == "generate${suffix}BuildConfig") dependsOn(validation)
    }
}
// Offline tests exercise the same guard used by every variant, without real keys.
tasks.register("testEnvironmentConfiguration") {
    doLast {
        var checks = 0
        check(validMapsKey("AIza" + "A".repeat(35)))
        listOf("", "invalid", "AIza" + "A".repeat(34), "AIza" + "A".repeat(35) + "\n").forEach {
            check(!validMapsKey(it)); checks++
        }
        environments.forEach { (_, env) ->
            fun valid() = Properties().apply {
                setProperty("FCA_BASE_URL", env.backend)
                setProperty("SUPABASE_URL", env.supabase)
                setProperty("OAUTH_CALLBACK_URI", env.callback)
                setProperty("SUPABASE_PUBLISHABLE_KEY", "sb_publishable_offline_test_fixture")
            }
            validateConfiguration(env, valid()); checks++
            val other = environments.values.single { it != env }
            mapOf("FCA_BASE_URL" to other.backend, "SUPABASE_URL" to other.supabase,
                "OAUTH_CALLBACK_URI" to other.callback, "SUPABASE_PUBLISHABLE_KEY" to "sb_secret_rejected").forEach { (key, value) ->
                check(runCatching { validateConfiguration(env, valid().apply { setProperty(key, value) }) }.isFailure)
                checks++
            }
            valid().stringPropertyNames().forEach { key ->
                check(runCatching { validateConfiguration(env, valid().apply { remove(key) }) }.isFailure)
                checks++
            }
            fun legacy(project: String, role: String) = "fixture." + Base64.getUrlEncoder().withoutPadding()
                .encodeToString("{\"ref\":\"$project\",\"role\":\"$role\"}".toByteArray()) + ".fixture"
            validateConfiguration(env, valid().apply {
                setProperty("SUPABASE_PUBLISHABLE_KEY", legacy(env.project, "anon"))
            }); checks++
            listOf(legacy(other.project, "anon"), legacy(env.project, "service_role"), "malformed").forEach { key ->
                check(runCatching { validateConfiguration(env, valid().apply {
                    setProperty("SUPABASE_PUBLISHABLE_KEY", key)
                }) }.isFailure)
                checks++
            }
        }
        logger.lifecycle("FCA environment guard checks passed: $checks")
    }
}
dependencies {
    implementation("com.google.android.libraries.ads.mobile.sdk:ads-mobile-sdk:1.7.0")
    implementation("com.google.android.ump:user-messaging-platform:4.0.0")
    implementation("com.google.android.gms:play-services-maps:20.1.0")
    "devImplementation"("com.google.firebase:firebase-messaging:24.1.2")
    "prodImplementation"("com.google.firebase:firebase-messaging:24.1.2")
    // Realtime only; REST and credential ownership stay with FCA's existing clients.
    implementation("io.github.jan-tennert.supabase:realtime-kt:3.2.2")
    implementation("io.ktor:ktor-client-okhttp:3.2.2")
    implementation(platform("androidx.compose:compose-bom:2026.02.01"))
    implementation("androidx.compose.material3:material3")
    implementation("androidx.activity:activity-compose:1.12.4")
    implementation("androidx.lifecycle:lifecycle-viewmodel-ktx:2.10.0")
    implementation("androidx.work:work-runtime-ktx:2.11.2")
    testImplementation("junit:junit:4.13.2")
    testImplementation("org.robolectric:robolectric:4.16.1")
    testImplementation("androidx.work:work-testing:2.11.2")
}

// Production must never fall back to a root, Dev or build-type Firebase file.
tasks.withType<com.google.gms.googleservices.GoogleServicesTask>().configureEach {
    if (name.startsWith("processProd")) {
        val source = file("src/prod/google-services.json")
        googleServicesJsonFiles.set(listOf(source))
        doFirst {
            val valid = runCatching {
                val json = groovy.json.JsonSlurper().parse(source) as Map<*, *>
                val project = json["project_info"] as Map<*, *>
                val clients = (json["client"] as List<*>).map { (it as Map<*, *>)["client_info"] as Map<*, *> }
                    .filter { (it["android_client_info"] as Map<*, *>)["package_name"] == "com.familycaragent.app" }
                project["project_id"] == "family-car-agent" && project["project_number"] == "249909620080" &&
                    clients.size == 1 && clients.single()["mobilesdk_app_id"] == "1:249909620080:android:c0f07c3b74400bfaee33b5"
            }.getOrDefault(false)
            require(valid) { "Production Firebase configuration is missing or does not match the approved registration" }
        }
    }
}
